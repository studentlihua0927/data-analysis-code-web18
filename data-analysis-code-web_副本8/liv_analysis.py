# -*- coding: utf-8 -*-
"""
LIV 数据分析（最终版 · 单文件输出）
- 读取旧格式文件名（x-x-xxxx）时：仍要求文件名包含 "OC" 或 "0V"
- 读取新格式文件名（xxxx-xx-xxC）时：不要求 "OC/0V"，只要是 CSV 即可
- 仅保留首行电压在 [-0.5, 0.5] 的文件
- 解析器件级数据列：
    ["Device Type","Threshold Current (mA)","Power at 150 mA (mW)","WPE (%)","Device ID"]
- 在同一个 DataFrame 中，紧跟在 "Device ID" 后追加 9 列（连续无空行、每分档只出现一次、每 5 取近似）：
    ["type 2","阈值电流 2","比例","type 3","150毫安功率 2","比例2","type 4","wpe 2","比例3"]
- 只生成一个最终文件： liv_summary.csv
"""

import os
import re
from collections import Counter
from typing import Optional, Dict, List

import numpy as np
import pandas as pd


# ========= 统计面板工具 =========

def _nearest_step_series(s: pd.Series, step: float = 5.0) -> pd.Series:
    """四舍五入到最近的 step 倍数（半入为上：12.5 -> 15）。"""
    s = pd.to_numeric(s, errors="coerce")
    return (np.floor((s + step / 2) / step) * step).astype(float)


def _panel_per_type(
    df: pd.DataFrame,
    type_col: str,
    value_col: str,
    panel_type_name: str,
    panel_value_name: str,
    panel_pct_name: str,
    step: float = 5.0,
) -> pd.DataFrame:
    """
    生成“去重分档 + 占比”的紧凑表（按类型；分档值只出现一次）。
    返回三列：[panel_type_name, panel_value_name, panel_pct_name]
    """
    key = _nearest_step_series(df[value_col], step)
    work = df[[type_col]].copy()
    work["__key__"] = key

    stats = (
        work.groupby(type_col, dropna=False)["__key__"]
            .value_counts(dropna=False)
            .rename("count")
            .reset_index()
            .sort_values([type_col, "__key__"])
    )

    # 百分比（各类型内归一化，和为 100）
    stats["__pct__"] = (
        stats.groupby(type_col, group_keys=False)["count"]
             .apply(lambda s_: (s_ / s_.sum() * 100).round(2))
             .values
    )

    stats = stats.rename(columns={type_col: panel_type_name, "__key__": panel_value_name})
    stats[panel_pct_name] = stats["__pct__"]
    return stats[[panel_type_name, panel_value_name, panel_pct_name]]


def pack_distributions_no_empty(
    df: pd.DataFrame,
    type_col: str,
    col_threshold: str,
    col_power150: str,
    col_wpe: str,
    step: float = 5.0,
) -> pd.DataFrame:
    """
    生成“连续无空行”的 9 列统计表（每个类型的每个分档只出现一次）。
    """
    p1 = _panel_per_type(df, type_col, col_threshold,
                         panel_type_name="type 2", panel_value_name="Threshold current 2", panel_pct_name="ratio 1",  step=step)
    p2 = _panel_per_type(df, type_col, col_power150,
                         panel_type_name="type 3", panel_value_name="150mA Power 2", panel_pct_name="ratio 2", step=step)
    p3 = _panel_per_type(df, type_col, col_wpe,
                         panel_type_name="type 4", panel_value_name="WPE 2",  panel_pct_name="ratio 3", step=step)

    max_len = max(len(p1), len(p2), len(p3))
    p1 = p1.reset_index(drop=True).reindex(range(max_len))
    p2 = p2.reset_index(drop=True).reindex(range(max_len))
    p3 = p3.reset_index(drop=True).reindex(range(max_len))

    return pd.concat([p1, p2, p3], axis=1)


# ========= 主流程工具 =========

# 新老两种 ID 格式正则
LEGACY_ID_RE   = r"\d-\d-\d{4}"                 # 例：1-6-2887  （保持不变）
# ⬇️ 修改点：新格式更宽，前缀≥4位数字，后接 1~3 段“-数字”，最后一段紧跟 C/c；不用锚到行尾以便匹配 *_LIV_* 情况
NEWSTYLE_ID_RE = r"\d{4,}(?:-\d+){1,3}[cC]"
UNION_ID_RE    = rf"(?:{LEGACY_ID_RE}|{NEWSTYLE_ID_RE})"


def _detect_type_from_filename(filename: str, fallback_device_id: Optional[str]) -> object:
    """根据文件名中的 -6-/-7-/-8- 判断类型；失败则从 device_id 兜底。
       旧式 device_id: 1-6-2828 -> 取 6
       新式 device_id: 1500-37-80C / 1500-03-210-55C -> 取 1500（前缀段，至少4位）
    """
    if "-6-" in filename:
        return 6
    if "-7-" in filename:
        return 7
    if "-8-" in filename:
        return 8
    if fallback_device_id:
        # 旧式：中段
        m = re.match(r"\d-(\d)-\d{4}$", fallback_device_id)
        if m:
            return int(m.group(1))
        # ⬇️ 新式：取最前面的数字段（至少4位）
        m2 = re.match(r"(\d{4,})(?:-\d+){1,3}[cC]$", fallback_device_id)
        if m2:
            return int(m2.group(1))
    return "Unknown"


def _power_at_150(current: pd.Series, power: pd.Series, tol: float = 0.0) -> Optional[float]:
    """
    返回 150 mA 处功率。
    - tol=0.0：严格等于 150（保持旧逻辑）
    - tol>0  ：使用最接近 150 且 |I-150|<=tol 的点
    """
    if tol <= 0:
        return power[current == 150].values[0] if 150 in current.values else None
    delta = (current - 150).abs()
    mask = delta <= tol
    if not mask.any():
        return None
    idx = delta[mask].idxmin()
    return power.loc[idx]


# ========= 对外主函数（接口与逻辑不变，仅“文件发现”扩展） =========

def run_liv(
    folder_path: str,
    power150_tolerance: float = 0.0,   # 若需要容差（如 0.5），传参即可；默认严格 150
    round_step: float = 5.0,           # “每 5 取近似”
    power_threshold_mw: float = 0.2    # 阈值功率判定
) -> str:
    """
    运行 LIV 数据分析，生成**一个**最终文件：liv_summary.csv
    - 旧格式（x-x-xxxx）仍需文件名包含 "OC" 或 "0V" 才纳入
    - 新格式（xxxx-xx-xxC 等）不需要 "OC/0V"，只要是 CSV 即纳入
    - 其它算法与输出完全不变
    """
    try:
        # ⬇️ 修改点：CSV 大小写不敏感
        all_csvs = sorted([f for f in os.listdir(folder_path) if f.lower().endswith(".csv")])

        # A) 旧格式：必须包含 "OC"/"0V" + 匹配旧式 ID
        legacy_files = [
            f for f in all_csvs
            if (("OC" in f) or ("0V" in f)) and re.search(LEGACY_ID_RE, f)
        ]

        # B) 新格式：只要匹配新式 ID 即可（不要求 "OC"/"0V"）
        newstyle_files = [
            f for f in all_csvs
            if re.search(NEWSTYLE_ID_RE, f)
        ]

        # 合并去重，保留排序稳定性
        seen = set()
        files = []
        for f in legacy_files + newstyle_files:
            if f not in seen:
                files.append(f); seen.add(f)

        if not files:
            return "未找到符合条件的 CSV 文件，请检查文件名格式与过滤规则。"

        latest_results: Dict[str, List[object]] = {}
        device_count = Counter()

        # 其余分析逻辑完全不变
        for file in files:
            file_path = os.path.join(folder_path, file)
            df = pd.read_csv(file_path)

            # 首行电压筛选（±0.5 V）
            first_voltage = pd.to_numeric(df.iloc[0, 1], errors="coerce")
            if not (-0.5 <= first_voltage <= 0.5):
                continue

            # 数值列
            current = pd.to_numeric(df.iloc[:, 0], errors="coerce")  # mA
            voltage = pd.to_numeric(df.iloc[:, 1], errors="coerce")  # V
            power   = pd.to_numeric(df.iloc[:, 2], errors="coerce")  # mW

            # 支持两种 ID：1-6-2828 或 1500-37-80C / 1500-03-210-55C 等
            m = re.findall(UNION_ID_RE, file)
            if not m:
                continue
            device_id = m[0]
            device_count[device_id] += 1

            # 阈值电流：首次功率 > 阈值 的电流
            threshold_idx = power[power > power_threshold_mw].index.min()
            threshold_current = current.iloc[threshold_idx] if pd.notna(threshold_idx) else None

            # 150 mA 功率（支持容差；默认严格等于 150）
            power_150 = _power_at_150(current, power, tol=power150_tolerance)

            # 最大 WPE (%)
            wpe_series = power / (current * voltage) * 100
            wpe_series = wpe_series.replace([float("inf"), -float("inf")], pd.NA).dropna()
            wpe_max = round(float(wpe_series.max()), 2) if not wpe_series.empty else None

            # 类型识别（或由 device_id 兜底）
            device_type = _detect_type_from_filename(file, device_id)

            # 只保留最后一次（后覆盖前）
            latest_results[device_id] = [
                device_type,
                threshold_current,
                power_150,
                wpe_max,
                device_id,
            ]

        # 汇总器件级 DataFrame（原始 5 列）
        result_df = pd.DataFrame(
            list(latest_results.values()),
            columns=[
                "Device Type",
                "Threshold Current (mA)",
                "Power at 150 mA (mW)",
                "WPE (%)",
                "Device ID",
            ],
        )

        # 生成紧凑 9 列统计面板，并“插入同一张表的 Device ID 后”
        packed_panel = pack_distributions_no_empty(
            result_df,
            type_col="Device Type",
            col_threshold="Threshold Current (mA)",
            col_power150="Power at 150 mA (mW)",
            col_wpe="WPE (%)",
            step=round_step,
        ).reset_index(drop=True)

        # 面板补齐到与 result_df 相同的长度（下方以 NaN 填充，不产生空行）
        panel_same_len = packed_panel.reindex(range(len(result_df))).reset_index(drop=True)

        # 插在 Device ID 后
        cols = list(result_df.columns)
        id_pos = cols.index("Device ID") if "Device ID" in cols else len(cols) - 1
        before = result_df.iloc[:, :id_pos + 1].reset_index(drop=True)
        after  = result_df.iloc[:,  id_pos + 1:].reset_index(drop=True)  # 兼容写法
        result_with_9 = pd.concat([before, panel_same_len, after], axis=1)

        # 只输出一个最终文件：liv_summary.csv
        out_path = os.path.join(folder_path, "liv_summary.csv")
        result_with_9.to_csv(out_path, index=False, encoding="utf-8-sig")

        # 汇报
        msg = (
            "分析完成！\n"
            f"总文件数：{len(files)}，有效器件数：{len(result_df)}\n"
            f"已生成：{os.path.basename(out_path)}（包含原始 5 列 + 追加 9 列；追加列位于 Device ID 后）"
        )
        dup = {k: v for k, v in device_count.items() if v > 1}
        if dup:
            msg += "\n重复测试器件：\n" + "\n".join(f"- {k}：{v} 次" for k, v in dup.items())
        return msg

    except Exception as e:
        return f"分析失败：{e}"


# ========= 直接运行（命令行调试用） =========
if __name__ == "__main__":
    folder = os.path.dirname(os.path.abspath(__file__))
    print(run_liv(folder))