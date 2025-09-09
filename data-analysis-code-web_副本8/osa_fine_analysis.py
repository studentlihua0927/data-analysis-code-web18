import os
import re
import pandas as pd

# 器件类型排序：6 < 7 < 8
_TYPE_SORT_KEY = {6: 0, 7: 1, 8: 2}

# 在整个文件名里寻找 x-x-xxxx(+) 片段；第三段至少4位
_ID_PATTERN = re.compile(r"(\d+)-(\d+)-(\d{4,})")

# 纯“数字,数字”数据行
_NUM_LINE = re.compile(r'^\s*[-+]?\d+(?:\.\d+)?\s*,\s*[-+]?\d+(?:\.\d+)?\s*$')

def _extract_device_id(file_name: str):
    """取文件名中“最后一个” x-x-xxxx(+) 作为 Device ID；无则返回 None。"""
    stem = os.path.splitext(os.path.basename(file_name))[0]
    matches = list(_ID_PATTERN.finditer(stem))
    if not matches:
        return None
    m = matches[-1]
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"

def _device_type_from_id(device_id: str):
    """从 Device ID 取中段为器件类型（6/7/8），并给排序键。"""
    m = _ID_PATTERN.fullmatch(device_id)
    if not m:
        return None, 9999
    mid = int(m.group(2))
    return mid, _TYPE_SORT_KEY.get(mid, 9999)

def _find_trace_data_start(lines):
    """返回 'trace data' 行的下一行索引；若无则返回 None。"""
    for i, line in enumerate(lines):
        if 'trace data' in line.lower():
            return i + 1
    return None

def _read_xy_after_row32(csv_path: str) -> pd.DataFrame | None:
    try:
        lines = open(csv_path, "r", encoding="ascii", errors="ignore").read().splitlines()
    except Exception:
        try:
            lines = open(csv_path, "r", encoding="latin1", errors="ignore").read().splitlines()
        except Exception:
            return None
    start = _find_trace_data_start(lines)
    if start is None:
        first_data_idx = None
        for i, line in enumerate(lines):
            if _NUM_LINE.match(line):
                first_data_idx = i
                break
        if first_data_idx is None:
            return None
        start = max(32, first_data_idx)

    xy = []
    for line in lines[start:]:
        if not _NUM_LINE.match(line):
            continue
        a, b = [p.strip() for p in line.split(",")]
        try:
            wl = float(a)
            pwr = float(b)
            xy.append((wl, pwr))
        except Exception:
            pass
    return pd.DataFrame(xy, columns=["wl", "pwr"]) if xy else pd.DataFrame(columns=["wl", "pwr"])

# ====================== 仅做“加法”的辅助功能 ======================

# 修改点：允许前面有 2~3 段，中间段长度不限，最后一段紧跟 C/c
_ID_PATTERN_C = re.compile(r"(\d{4,})(?:-\d+){1,3}[cC]$")

def _extract_device_id_fallback(file_name: str):
    stem = os.path.splitext(os.path.basename(file_name))[0]
    matches = list(_ID_PATTERN_C.finditer(stem))
    if not matches:
        return None
    m = matches[-1]
    return m.group(0).upper()  # 统一大写 C

def _device_type_from_id_fallback(device_id: str):
    """兜底：器件类型取最前面四位数字。"""
    m = _ID_PATTERN_C.fullmatch(device_id)
    if not m:
        return None, 9999
    first4 = int(m.group(1)[:4])
    return first4, _TYPE_SORT_KEY.get(first4, 9999)

def _extract_ctrwl(csv_path: str):
    num_pat = re.compile(r'[-+]?\d+(?:\.\d+)?')
    text = None
    for enc in ("ascii", "latin1", "utf-8"):
        try:
            text = open(csv_path, "r", encoding=enc, errors="ignore").read()
            break
        except Exception:
            continue
    if text is None:
        return float("nan")
    for line in text.splitlines():
        if "ctrwl" in line.lower():
            m = num_pat.search(line)
            if m:
                try:
                    return float(m.group(0))
                except Exception:
                    return float("nan")
    return float("nan")

# ====================== 主函数 ======================

def run_osa_fine(folder_path: str):
    csv_files = sorted(
        (f for f in os.listdir(folder_path) if f.lower().endswith(".csv")),
        key=lambda f: os.path.getmtime(os.path.join(folder_path, f))
    )
    rows = []
    for fname in csv_files:
        fpath = os.path.join(folder_path, fname)

        dev_id = _extract_device_id(fname)
        if dev_id is None:
            dev_id = _extract_device_id_fallback(fname)
        if dev_id is None:
            continue

        df_xy = _read_xy_after_row32(fpath)
        if df_xy is None or df_xy.empty:
            continue

        peak = float(df_xy["pwr"].max())
        thr = peak - 3.0
        df_thr = df_xy[df_xy["pwr"] >= thr].sort_values("wl").reset_index(drop=True)

        segments = []
        start = 0
        for i in range(1, len(df_thr)):
            if (df_thr.loc[i, "wl"] - df_thr.loc[i-1, "wl"]) > 0.04:
                seg = df_thr.iloc[start:i]
                if len(seg) >= 2:
                    segments.append(seg)
                start = i
        seg = df_thr.iloc[start:]
        if len(seg) >= 2:
            segments.append(seg)

        cnt3 = len(segments)
        if segments:
            per_seg_max = [float(seg["pwr"].max()) for seg in segments]
            minp = min(per_seg_max)
        else:
            minp = float("nan")

        ctrwl = _extract_ctrwl(fpath)

        dev_type, sortkey = _device_type_from_id(dev_id)
        if dev_type is None:
            dev_type, sortkey = _device_type_from_id_fallback(dev_id)
        if dev_type is None:
            continue

        rows.append((dev_type, round(peak, 2), cnt3,
                     (round(minp, 2) if pd.notna(minp) else minp),
                     (round(ctrwl, 2) if pd.notna(ctrwl) else ctrwl),
                     dev_id, sortkey))

    if rows:
        df_out = pd.DataFrame(
            rows,
            columns=["器件类型", "Peak Power", "3dBm 通道数", "最小功率", "中心波长", "Device ID", "__sortkey__"]
        ).sort_values(by="__sortkey__", kind="mergesort").drop(columns="__sortkey__")
    else:
        df_out = pd.DataFrame(columns=["器件类型", "Peak Power", "3dBm 通道数", "最小功率", "中心波长", "Device ID"])

    if not df_out.empty:
        # ---- 计算每种类型下“3dBm 通道数 >= 8”的比例（以唯一 Device ID 为单位），并只在每个类型的第一行展示 ----
        id_max = (
            df_out.groupby(["器件类型", "Device ID"], as_index=False)["3dBm 通道数"]
                  .max()
                  .rename(columns={"3dBm 通道数": "ID最大3dBm通道数"})
        )

        # 分母：该类型下不同 Device ID 数量
        denom = id_max.groupby("器件类型")["Device ID"].nunique()

        # 分子：该类型下“最大通道数 >= 8”的 Device ID 集合
        id_ge8 = id_max[id_max["ID最大3dBm通道数"] >= 8]
        ge8_ids_per_type = (
            id_ge8.sort_values(["器件类型", "Device ID"])
                 .groupby("器件类型")["Device ID"].apply(list)
        )
        numer = id_ge8.groupby("器件类型")["Device ID"].nunique()

        # 百分比（整数百分比：33% 这种）
        ratio_pct_int = ((numer / denom) * 100).fillna(0).round(0).astype(int)

        def _fmt_cell(t):
            pct = ratio_pct_int.get(t, 0)
            ids = ge8_ids_per_type.get(t, [])
            inner = "，".join(ids)
            return f"{pct}%（{inner}）" if len(ids) > 0 or pct > 0 else "0%（）"

        # 先加空列；排序后仅在每个类型的第一行填入
        df_out["3dBm≥8比例(按类型)"] = ""

        # ---- 排序：类型(6→7→8) → Device ID 升序 → 同一 Device ID 内 3dBm 通道数升序 ----
        df_out = df_out.sort_values(
            by=["器件类型", "Device ID", "3dBm 通道数"],
            ascending=[True, True, True],
            kind="mergesort"
        ).reset_index(drop=True)

        # 仅在每个“器件类型”的第一行填入比例字符串，其余行留空
        first_idx_per_type = df_out.groupby("器件类型", sort=False).head(1).index
        for idx in first_idx_per_type:
            tval = df_out.at[idx, "器件类型"]
            df_out.at[idx, "3dBm≥8比例(按类型)"] = _fmt_cell(tval)

    out_path = os.path.join(folder_path, "osa_fine_summary.csv")
    df_out.to_csv(out_path, index=False, encoding="utf-8-sig")
    return df_out

if __name__ == "__main__":
    folder = os.path.dirname(os.path.abspath(__file__))
    print(run_osa_fine(folder))