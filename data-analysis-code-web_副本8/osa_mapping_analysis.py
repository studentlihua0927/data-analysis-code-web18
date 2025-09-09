import os
import re
import pandas as pd
import openpyxl  # ✅ 确保读取 .xlsx 时使用 openpyxl 引擎

# 器件类型排序：6 < 7 < 8（仅认 6/7/8）
_TYPE_SORT_KEY = {6: 0, 7: 1, 8: 2}

# 取文件名中“最后一个” x-x-xxxx（第三段≥4位）作为 Device ID
_ID_PATTERN = re.compile(r"(\d+)-(\d+)-(\d{4,})")

def _extract_device_id(file_name: str):
    """返回文件名中最后一个 x-x-xxxx 片段作为 Device ID；无匹配返回 None。"""
    stem = os.path.splitext(os.path.basename(file_name))[0]
    matches = list(_ID_PATTERN.finditer(stem))
    if not matches:
        return None
    m = matches[-1]
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"

def _device_type_from_id(device_id: str):
    """由 Device ID 的中段得到器件类型（仅 6/7/8 有效），返回 (type, sortkey)。"""
    m = _ID_PATTERN.fullmatch(device_id)
    if not m:
        return None, 9999
    mid = int(m.group(2))
    if mid in _TYPE_SORT_KEY:
        return mid, _TYPE_SORT_KEY[mid]
    return None, 9999  # 非 6/7/8 直接视为无效

def _read_second_column_max_int(xlsx_path: str):
    """
    读取 Excel 第一张表，取第 2 列的最大值并取整（int(round(max))）。
    若列不足/有前导说明行，则尝试 skiprows=1..5。
    失败返回 None。
    """
    def get_max_int(df_):
        if df_.shape[1] < 2:
            return None
        y = pd.to_numeric(df_.iloc[:, 1], errors="coerce").dropna()
        if y.empty:
            return None
        return int(round(float(y.max())))

    try:
        df = pd.read_excel(xlsx_path, sheet_name=0, header=0)
        v = get_max_int(df)
        if v is not None:
            return v
    except Exception:
        pass

    for skip in range(1, 6):
        try:
            df_try = pd.read_excel(xlsx_path, sheet_name=0, header=0, skiprows=skip)
            v = get_max_int(df_try)
            if v is not None:
                return v
        except Exception:
            continue
    return None

def run_osa_mapping(folder_path: str):
    """
    仅处理 .xlsx；输出列顺序：器件类型, Peak Number, Device ID
    规则：
      - Device ID = 文件名中“最后一个” x-x-xxxx
      - 器件类型 = Device ID 中段（仅 6/7/8，其他跳过）
      - Peak Number = 第一张表第 2 列最大值（取整）
      - 同一 Device ID 仅保留修改时间最新的一条
      - 写出 osa_mapping_summary.csv；返回中文概述字符串
    """
    xlsx_files = sorted(
        (f for f in os.listdir(folder_path) if f.lower().endswith(".xlsx")),
        key=lambda f: os.path.getmtime(os.path.join(folder_path, f))
    )

    # device_id -> (器件类型, Peak Number, Device ID, sortkey, mtime)
    latest = {}

    for fname in xlsx_files:
        fpath = os.path.join(folder_path, fname)
        mtime = os.path.getmtime(fpath)

        dev_id = _extract_device_id(fname)
        if dev_id is None:
            continue

        dev_type, sortkey = _device_type_from_id(dev_id)
        if dev_type is None:  # 过滤非 6/7/8
            continue

        peak_number = _read_second_column_max_int(fpath)
        if peak_number is None:
            continue

        # 只在更新时覆盖，保证“新数据迭代老数据”
        if (dev_id not in latest) or (mtime >= latest[dev_id][-1]):
            latest[dev_id] = (dev_type, peak_number, dev_id, sortkey, mtime)

    if not latest:
        # 仍写出空表，避免前端报错
        pd.DataFrame(columns=["器件类型", "Peak Number", "Device ID"]).to_csv(
            os.path.join(folder_path, "osa_mapping_summary.csv"),
            index=False, encoding="utf-8-sig"
        )
        return "未分析出任何有效数据。"

    df_out = pd.DataFrame(
        [(v[0], v[1], v[2], v[3]) for v in latest.values()],
        columns=["器件类型", "Peak Number", "Device ID", "__sortkey__"]
    ).sort_values(by="__sortkey__", kind="mergesort").drop(columns="__sortkey__")

    out_path = os.path.join(folder_path, "osa_mapping_summary.csv")
    df_out.to_csv(out_path, index=False, encoding="utf-8-sig")

    return f"OSA Mapping 分析完成，共分析 {len(df_out)} 个器件。"


# =========================
# 新增功能（仅增加，不改动上面任何原逻辑）：
# 1) 在现有 CSV 右侧追加三列：器件类型2、3dBm通道数、在该类型占比例
# 2) “同样的 3dBm 通道数不重复出现”——以唯一 (器件类型2, 3dBm通道数) 组合生成一个紧凑表
# 3) 新增三列区域按 “器件类型2 升序、3dBm通道数 升序” 排列；中间不插入空行
# 4) 左侧原始明细与右侧统计表并排输出（必要时对齐到相同行数）
# =========================

def _build_unique_stats_block(df_left: pd.DataFrame) -> pd.DataFrame:
    """基于左侧三列明细，生成右侧紧凑统计块（不重复、已排序、无空行）。"""
    tmp = df_left.copy()
    # 计算 (类型, 通道数) 唯一组合与占比
    tmp["器件类型2"]   = tmp["器件类型"]
    tmp["3dBm通道数"] = pd.to_numeric(tmp["Peak Number"], errors="coerce").fillna(0).astype(int)

    grp = tmp.groupby(["器件类型2", "3dBm通道数"], dropna=False).size().rename("freq").reset_index()
    type_total = tmp.groupby("器件类型2").size().rename("type_total").reset_index()
    freq_map = grp.merge(type_total, on="器件类型2", how="left")
    freq_map["在该类型占比例"] = (freq_map["freq"] / freq_map["type_total"]).round(4)

    # 只保留三列，并进行升序排序：先类型再通道
    right = freq_map[["器件类型2", "3dBm通道数", "在该类型占比例"]].sort_values(
        by=["器件类型2", "3dBm通道数"], ascending=[True, True], kind="mergesort"
    ).reset_index(drop=True)

    return right

def _concat_left_right_no_gaps(df_left: pd.DataFrame, df_right: pd.DataFrame) -> pd.DataFrame:
    """
    将左侧明细与右侧紧凑统计块水平拼接：
    - 不在右侧块内部产生空行；
    - 若两侧行数不同，以较大行数为准，对较小一侧“向下填充空白到末尾”（底部空是不可避免的，对中间不插空行）。
    """
    n_left  = len(df_left)
    n_right = len(df_right)
    n = max(n_left, n_right)

    # 对齐行数：右侧不足则在底部补空，左侧同理
    if n_left < n:
        pad_rows = pd.DataFrame([["", "", ""]] * (n - n_left), columns=df_left.columns)
        df_left_padded = pd.concat([df_left, pad_rows], axis=0, ignore_index=True)
    else:
        df_left_padded = df_left.copy()

    if n_right < n:
        pad_cols = ["器件类型2", "3dBm通道数", "在该类型占比例"]
        pad_rows = pd.DataFrame([["", "", ""]] * (n - n_right), columns=pad_cols)
        df_right_padded = pd.concat([df_right, pad_rows], axis=0, ignore_index=True)
    else:
        df_right_padded = df_right.copy()

    # 并排拼接
    combined = pd.concat([df_left_padded, df_right_padded], axis=1)
    return combined

def _append_three_columns_block(folder_path: str) -> str:
    """
    读取已有 osa_mapping_summary.csv（左三列明细），
    在右侧并排追加“紧凑统计块”（器件类型2、3dBm通道数、在该类型占比例），
    统计块内部不重复、不留空行，且按数值升序排序。
    """
    csv_path = os.path.join(folder_path, "osa_mapping_summary.csv")
    if not os.path.exists(csv_path):
        return "未找到输出 CSV。"

    left = pd.read_csv(csv_path, encoding="utf-8-sig")

    # 检查必要列
    needed = ["器件类型", "Peak Number", "Device ID"]
    for c in needed:
        if c not in left.columns:
            return f"输出缺少必要列“{c}”。"

    # 构造右侧紧凑统计块（不重复、排序）
    right = _build_unique_stats_block(left)

    # 拼接（右块内部无空行；若左右高度不同，仅在“末尾”补空以对齐）
    combined = _concat_left_right_no_gaps(left, right)

    # 覆盖写回
    combined.to_csv(csv_path, index=False, encoding="utf-8-sig")
    return "已在右侧追加三列（不重复且升序，无中间空行）。"

def run_osa_mapping_augmented(folder_path: str):
    """
    包装器：先执行原始 run_osa_mapping 生成左侧三列，再并排追加右侧“紧凑统计块”，
    满足：
      - 新块内部不重复；
      - “器件类型2、3dBm通道数”均按从小到大排序；
      - 不在统计块内部产生空行（仅在底部为对齐可能补空）。
    """
    msg = run_osa_mapping_original(folder_path)  # 调用原版生成左三列
    extra = _append_three_columns_block(folder_path)
    return msg + " " + extra

# 保留原函数引用，再把公开名指向增强版，保证旧调用也得到追加后的结果
run_osa_mapping_original = run_osa_mapping
run_osa_mapping = run_osa_mapping_augmented

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: python osa_mapping_analysis.py <folder_path>")
        sys.exit(1)
    folder = sys.argv[1]
    result_msg = run_osa_mapping(folder)
    print(result_msg)