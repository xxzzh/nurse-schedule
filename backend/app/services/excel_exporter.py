from __future__ import annotations

import io
from collections import defaultdict
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.engine.types import AuditReportDTO, DeptPolicyDTO, NurseProfileDTO, SlotDTO
from app.engine.validator import build_date_range

WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]
SHIFT_LABEL = {"D": "白", "E": "小夜", "N": "大夜"}
SOURCE_TAG = {
    "URGENT_COVER": "(顶)",
    "MAKEUP_SHIFT": "(补)",
    "MUTUAL_SWAP": "(换)",
}


def build_schedule_excel_bytes(
    dept_name: str,
    plan_name: str,
    start_date: date,
    end_date: date,
    plan_status: str,
    nurses: list[NurseProfileDTO],
    slots: list[SlotDTO],
    policy: DeptPolicyDTO,
    audit_report: AuditReportDTO,
) -> bytes:
    """
    Generate a clean, print-ready (A4 Landscape, fit-to-1-page-wide) hospital bulletin-board
    Excel workbook (.xlsx) with two sheets:
    - Sheet 1: 病区排班总表 (color-coded D/E/N/REST cells + per-nurse totals + daily shift check row)
    - Sheet 2: 审查与逐人关怀体检 (validity & 6-dimension scores + per-nurse wellbeing checkup)
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "病区排班总表"

    dates = build_date_range(start_date, end_date)
    num_days = len(dates)

    # Color & border styles
    thin = Side(border_style="thin", color="CBD5E1")
    border_all = Border(left=thin, right=thin, top=thin, bottom=thin)

    fill_title = PatternFill("solid", fgColor="0F766E")
    fill_sub = PatternFill("solid", fgColor="F0FDFA")
    fill_header = PatternFill("solid", fgColor="F1F5F9")
    fill_wknd_hdr = PatternFill("solid", fgColor="FEF3C7")
    fill_d = PatternFill("solid", fgColor="FEF3C7")       # 白班 浅暖黄
    fill_e = PatternFill("solid", fgColor="EDE9FE")       # 小夜 浅淡紫
    fill_n = PatternFill("solid", fgColor="E0F2FE")       # 大夜 浅天蓝
    fill_rest_ok = PatternFill("solid", fgColor="DCFCE7") # 获批休息 浅翠绿
    fill_summary = PatternFill("solid", fgColor="F8FAFC")

    font_title = Font(name="Microsoft YaHei", size=14, bold=True, color="FFFFFF")
    font_sub = Font(name="Microsoft YaHei", size=10, bold=False, color="0F766E")
    font_hdr = Font(name="Microsoft YaHei", size=10, bold=True, color="0F172A")
    font_cell = Font(name="Microsoft YaHei", size=10, bold=False, color="0F172A")
    font_bold = Font(name="Microsoft YaHei", size=10, bold=True, color="0F172A")
    font_muted = Font(name="Microsoft YaHei", size=9, color="94A3B8")

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    # Columns: 1=工号, 2=姓名, 3=层级/标签, 4..(3+num_days)=日期, next 5=总班/工时/白/小/大
    total_cols = 3 + num_days + 5

    # Row 1: Big Title
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    c1 = ws.cell(row=1, column=1, value=f"{dept_name} · {plan_name}（{start_date.isoformat()} 至 {end_date.isoformat()}）")
    c1.font = font_title
    c1.fill = fill_title
    c1.alignment = align_center
    ws.row_dimensions[1].height = 30

    # Row 2: Subtitle with Audit Score & Shift Legend
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    valid_text = "临床有效（0硬违规）" if audit_report.is_valid else f"存在{audit_report.hard_violation_cnt}项硬违规"
    c2 = ws.cell(
        row=2,
        column=1,
        value=(
            f"状态：{plan_status}  |  双维审查：{valid_text} · 人性化 {audit_report.humanity_score}分 ({audit_report.grade}级)  |  "
            "班次说明：白(08:00-16:00)  小夜(16:00-24:00)  大夜(00:00-08:00)  (顶)=应急顶班  (补)=智能补班  (换)=协议换班"
        ),
    )
    c2.font = font_sub
    c2.fill = fill_sub
    c2.alignment = align_center
    ws.row_dimensions[2].height = 22

    # Row 3: Table Headers
    headers_left = ["工号", "姓名", "层级 / 关怀"]
    for idx, text in enumerate(headers_left, start=1):
        cell = ws.cell(row=3, column=idx, value=text)
        cell.font = font_hdr
        cell.fill = fill_header
        cell.alignment = align_center
        cell.border = border_all

    for i, d in enumerate(dates):
        col = 4 + i
        wk = WEEKDAY_CN[d.weekday()]
        cell = ws.cell(row=3, column=col, value=f"{d.strftime('%m/%d')}\n周{wk}")
        cell.font = font_hdr
        cell.fill = fill_wknd_hdr if d.weekday() >= 5 else fill_header
        cell.alignment = align_center
        cell.border = border_all

    summary_headers = ["总班", "工时(h)", "白班", "小夜", "大夜"]
    for j, text in enumerate(summary_headers):
        col = 4 + num_days + j
        cell = ws.cell(row=3, column=col, value=text)
        cell.font = font_hdr
        cell.fill = fill_header
        cell.alignment = align_center
        cell.border = border_all
    ws.row_dimensions[3].height = 30

    # Index slots by (nurse_id, date)
    slot_lookup: dict[tuple[int, date], SlotDTO] = {}
    daily_counts: dict[tuple[date, str], int] = defaultdict(int)
    for sl in slots:
        key = (sl.nurse_id, sl.shift_date)
        if key not in slot_lookup or sl.status == "ACTIVE":
            slot_lookup[key] = sl
        if sl.status == "ACTIVE":
            daily_counts[(sl.shift_date, sl.shift_code)] += 1

    # Rows 4..(3+len(nurses)): Nurse Schedule Matrix
    for r_offset, nurse in enumerate(nurses):
        row_idx = 4 + r_offset
        ws.row_dimensions[row_idx].height = 22

        c_emp = ws.cell(row=row_idx, column=1, value=nurse.employee_no)
        c_emp.font = font_cell
        c_emp.alignment = align_center
        c_emp.border = border_all

        c_name = ws.cell(row=row_idx, column=2, value=nurse.full_name)
        c_name.font = font_bold
        c_name.alignment = align_center
        c_name.border = border_all

        tags = [nurse.nursing_level] + [t for t in nurse.care_tags(policy) if "带教" not in t][:2]
        c_tag = ws.cell(row=row_idx, column=3, value="·".join(tags))
        c_tag.font = Font(name="Microsoft YaHei", size=9, color="475569")
        c_tag.alignment = align_center
        c_tag.border = border_all

        d_cnt = e_cnt = n_cnt = 0
        for i, d in enumerate(dates):
            col = 4 + i
            sl = slot_lookup.get((nurse.nurse_id, d))
            cell = ws.cell(row=row_idx, column=col)
            cell.alignment = align_center
            cell.border = border_all

            if sl is None:
                cell.value = "休"
                cell.font = font_muted
            elif sl.status == "REST_APPROVED":
                cell.value = "休(批)"
                cell.font = Font(name="Microsoft YaHei", size=9, bold=True, color="166534")
                cell.fill = fill_rest_ok
            else:
                suffix = SOURCE_TAG.get(sl.source_type, "")
                cell.value = f"{SHIFT_LABEL.get(sl.shift_code, sl.shift_code)}{suffix}"
                cell.font = font_bold
                if sl.shift_code == "D":
                    cell.fill = fill_d
                    d_cnt += 1
                elif sl.shift_code == "E":
                    cell.fill = fill_e
                    e_cnt += 1
                else:
                    cell.fill = fill_n
                    n_cnt += 1

        tot = d_cnt + e_cnt + n_cnt
        for j, val in enumerate([tot, tot * 8, d_cnt, e_cnt, n_cnt]):
            col = 4 + num_days + j
            sc = ws.cell(row=row_idx, column=col, value=val)
            sc.font = font_bold if j == 0 else font_cell
            sc.fill = fill_summary
            sc.alignment = align_center
            sc.border = border_all

    # Bottom Daily Shift Coverage Check Rows (白 / 小夜 / 大夜)
    base_footer_row = 4 + len(nurses)
    for idx_s, (code, label, fill_c) in enumerate([("D", "白班在岗人数", fill_d), ("E", "小夜在岗人数", fill_e), ("N", "大夜在岗人数", fill_n)]):
        r = base_footer_row + idx_s
        ws.row_dimensions[r].height = 20
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        lbl = ws.cell(row=r, column=1, value=label)
        lbl.font = font_bold
        lbl.fill = fill_c
        lbl.alignment = align_center
        for cc in range(1, 4):
            ws.cell(row=r, column=cc).border = border_all

        row_sum = 0
        for i, d in enumerate(dates):
            cnt = daily_counts[(d, code)]
            row_sum += cnt
            c = ws.cell(row=r, column=4 + i, value=cnt)
            c.font = font_bold
            c.fill = fill_c
            c.alignment = align_center
            c.border = border_all

        ws.merge_cells(start_row=r, start_column=4 + num_days, end_row=r, end_column=total_cols)
        sc = ws.cell(row=r, column=4 + num_days, value=f"合计 {row_sum} 人次")
        sc.font = font_bold
        sc.fill = fill_summary
        sc.alignment = align_center
        for cc in range(4 + num_days, total_cols + 1):
            ws.cell(row=r, column=cc).border = border_all

    # Column widths & Freeze panes & Print settings (A4 Landscape fit to 1 page wide)
    ws.column_dimensions["A"].width = 8
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 16
    for i in range(num_days):
        ws.column_dimensions[get_column_letter(4 + i)].width = 7.5
    for j in range(5):
        ws.column_dimensions[get_column_letter(4 + num_days + j)].width = 7.5

    ws.freeze_panes = "D4"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    # =========================================================================
    # SHEET 2: 人性化审查与逐人关怀体检
    # =========================================================================
    ws2 = wb.create_sheet("审查与逐人关怀体检")
    ws2.merge_cells("A1:K1")
    t2 = ws2.cell(row=1, column=1, value=f"{dept_name} 排班有效性及人性化深度审查报告（{audit_report.humanity_score}分 · {audit_report.grade}级）")
    t2.font = font_title
    t2.fill = fill_title
    t2.alignment = align_center
    ws2.row_dimensions[1].height = 28

    # Dimension Summary Table
    ws2.cell(row=3, column=1, value="审查维度").font = font_hdr
    ws2.cell(row=3, column=2, value="得分").font = font_hdr
    ws2.cell(row=3, column=3, value="满分").font = font_hdr
    ws2.merge_cells("D3:K3")
    ws2.cell(row=3, column=4, value="详细诊断说明").font = font_hdr
    for cc in range(1, 12):
        ws2.cell(row=3, column=cc).fill = fill_header
        ws2.cell(row=3, column=cc).border = border_all
        ws2.cell(row=3, column=cc).alignment = align_center if cc <= 3 else align_left

    cur_r = 4
    for dim in audit_report.dimension_scores:
        ws2.cell(row=cur_r, column=1, value=dim.label).font = font_bold
        ws2.cell(row=cur_r, column=2, value=dim.score).font = font_bold
        ws2.cell(row=cur_r, column=3, value=dim.max_score).font = font_cell
        ws2.merge_cells(start_row=cur_r, start_column=4, end_row=cur_r, end_column=11)
        ws2.cell(row=cur_r, column=4, value=dim.detail).font = font_cell
        for cc in range(1, 12):
            ws2.cell(row=cur_r, column=cc).border = border_all
            ws2.cell(row=cur_r, column=cc).alignment = align_center if cc <= 3 else align_left
        cur_r += 1

    cur_r += 1
    wb_headers = ["护士姓名", "年龄", "层级", "关怀标签", "总班数", "工时(h)", "白/小/大", "周末班", "最长连班", "疲劳指数", "人性化关怀点评"]
    for idx, h in enumerate(wb_headers, start=1):
        c = ws2.cell(row=cur_r, column=idx, value=h)
        c.font = font_hdr
        c.fill = fill_header
        c.alignment = align_center
        c.border = border_all
    cur_r += 1

    for w in audit_report.nurse_wellbeing:
        vals = [
            w.nurse_name,
            w.age,
            w.nursing_level,
            "、".join(w.care_tags) if w.care_tags else "常规",
            w.total_shifts,
            w.total_hours,
            f"{w.day_shifts}/{w.evening_shifts}/{w.night_shifts}",
            w.weekend_shifts,
            f"{w.max_consecutive_days}天",
            w.fatigue_index,
            w.humanity_comment,
        ]
        for idx, val in enumerate(vals, start=1):
            c = ws2.cell(row=cur_r, column=idx, value=val)
            c.font = font_bold if idx == 1 else font_cell
            c.alignment = align_left if idx in (4, 11) else align_center
            c.border = border_all
        cur_r += 1

    widths_2 = [12, 7, 7, 22, 8, 9, 11, 8, 10, 10, 42]
    for i, w_val in enumerate(widths_2, start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w_val
    ws2.page_setup.orientation = ws2.ORIENTATION_LANDSCAPE
    ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
    ws2.sheet_properties.pageSetUpPr.fitToPage = True
    ws2.page_setup.fitToWidth = 1
    ws2.page_setup.fitToHeight = 0

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
