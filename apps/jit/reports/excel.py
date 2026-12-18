"""The Excel export: current inventory plus the records of the chosen period."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from ..models import Issue, PlanLine, Receipt, StockAdjustment
from .dashboard import dashboard_data
from .history import history_rows


def add_sheet(workbook, title, header, rows):
    sheet = workbook.create_sheet(title)
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    for cells in sheet.iter_rows(min_row=2):
        for cell in cells:
            if cell.data_type == "f":  # typed text such as "=1+1" must stay text, never run as a formula
                cell.data_type = "s"
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0A4FA6")
    for column in sheet.columns:
        longest = max(len(str(cell.value or "")) for cell in column)
        sheet.column_dimensions[column[0].column_letter].width = min(46, max(10, longest + 2))
    sheet.freeze_panes = "A2"


def build_workbook(area, date_from, date_to):
    workbook = Workbook()
    workbook.remove(workbook.active)
    add_current_sheets(workbook, dashboard_data(area))
    add_record_sheets(workbook, area, date_from, date_to)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def add_current_sheets(workbook, data):
    add_sheet(
        workbook, "Inventory",
        ["Model", "P/N", "Description", "QPA", "Stock now", "Use / hr", "Work hours left", "Hours incl. plan",
         "Plan today", "Received today", "Still to come", f"Plan {data['day1']}", f"Plan {data['day2']}", "Status"],
        [[r["model_name"], r["pn"], r["description"], r["qpa"], r["stock"], r["use_per_hour"], r["hours_left"],
          r["hours_incl_plan"], r["plan_today"], r["received_today"], r["to_come"], r["plan_day1"], r["plan_day2"],
          r["status"]] for r in data["rows"]])

    rows = []
    for model in data["models"]:
        run = model["run"]
        if run:
            runs_out = f"{run['runs_out']['date']} {run['runs_out']['clock']}" if run["runs_out"] else ""
            rows.append([model["name"], model["units_per_hour"], run["hours"], run["units"], runs_out,
                         run["limited_by"]["pn"], run["status"]])
    add_sheet(workbook, "Model run time",
              ["Model", "Units per hour", "Work hours left", "Units that can be built", "Runs out at", "Limited by P/N",
               "Status"], rows)


def add_record_sheets(workbook, area, date_from, date_to):
    def records(model):
        return (model.objects.filter(part__product_model__area=area, day__gte=date_from, day__lte=date_to)
                .select_related("part__product_model"))

    plan = []
    for line in records(PlanLine).prefetch_related("receipts"):
        received = sum(receipt.qty for receipt in line.receipts.all())
        plan.append([line.day, line.part.product_model.name, line.part.pn, line.part.description, line.qty, received,
                     max(0, line.qty - received)])
    add_sheet(workbook, "Daily plan", ["Date", "Model", "P/N", "Description", "Planned", "Received", "Remaining"], plan)

    add_sheet(workbook, "Receiving",
              ["Day", "Time", "Model", "P/N", "Qty", "Plan day", "Unplanned", "Remark", "User"],
              [[r.day, r.time, r.part.product_model.name, r.part.pn, r.qty, r.plan_day, "Yes" if r.unplanned else "",
                r.remark, r.user.username] for r in records(Receipt).select_related("part__product_model", "user")])
    add_sheet(workbook, "Issue",
              ["Day", "Time", "Model", "P/N", "Qty", "Line", "Type", "Pallets or units", "User"],
              [[i.day, i.time, i.part.product_model.name, i.part.pn, i.qty, i.line, i.issue_type, i.count,
                i.user.username] for i in records(Issue).select_related("part__product_model", "user")])
    add_sheet(workbook, "Adjustments",
              ["Day", "Time", "Model", "P/N", "In system", "Counted", "Difference", "Reason", "Note", "User"],
              [[a.day, a.time, a.part.product_model.name, a.part.pn, a.system_qty, a.counted_qty, a.difference,
                a.get_reason_display(), a.note, a.user.username]
               for a in records(StockAdjustment).select_related("part__product_model", "user")])
    add_sheet(workbook, "History",
              ["Day", "Time", "Type", "ID", "Model", "P/N", "Qty", "Remain", "Detail", "User"],
              [[h["day"], h["time"], h["kind"], h["ref"], h["model_name"], h["pn"], h["qty"], h["remain"], h["detail"],
                h["username"]] for h in history_rows(area, date_from, date_to)])
