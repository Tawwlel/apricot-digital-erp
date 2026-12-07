"""Employees, daily attendance and monthly payroll (with payslips). HR Manager and Co-CEO only.

Pay rules (kept simple and printed on every payslip):
  daily rate  = monthly salary / days in the month
  absent day  = one daily rate deducted; half day = half; paid leave = no deduction
  overtime    = overtime hours x (daily rate / 8) x 2   (double rate)
  net pay     = salary - absence deduction + overtime + bonus - advance
"""
from __future__ import annotations

import calendar
from datetime import date

from . import services
from .services import BusinessError
from .store import Store

STATUSES = ("present", "absent", "leave", "half_day", "late")


def add_employee(store: Store, user: dict, data: dict) -> dict:
    name = (data.get("full_name") or "").strip()
    if len(name) < 2:
        raise BusinessError("Employee name is required.")
    if float(data.get("monthly_salary") or 0) < 0:
        raise BusinessError("Salary cannot be negative.")
    row = store.insert("hr_employees", dict(
        business_id=user["business_id"], full_name=name, designation=data.get("designation"), phone=data.get("phone"),
        join_date=data.get("join_date") or date.today().isoformat(), monthly_salary=float(data.get("monthly_salary") or 0)))
    services.trail(store, user, "create", "hr_employee", row["id"], name)
    return row


def update_employee(store: Store, user: dict, emp_id: str, patch: dict) -> dict:
    e = store.get("hr_employees", emp_id)
    if not e or e["business_id"] != user["business_id"]:
        raise BusinessError("Employee not found.")
    clean = {k: v for k, v in patch.items() if v is not None and k in ("full_name", "designation", "phone", "monthly_salary", "active", "join_date")}
    if clean.get("monthly_salary", 0) < 0:
        raise BusinessError("Salary cannot be negative.")
    services.trail(store, user, "update", "hr_employee", emp_id, ", ".join(k for k in clean))
    return store.update("hr_employees", emp_id, clean)


def mark_day(store: Store, user: dict, day: str, entries: list[dict]) -> int:
    bid = user["business_id"]
    try:
        date.fromisoformat(day)
    except ValueError:
        raise BusinessError("Date must look like 2026-11-03.") from None
    if date.fromisoformat(day) > date.today():
        raise BusinessError("You cannot mark attendance for a future date.")
    if services_locked(store, bid, day[:7]):
        raise BusinessError(f"Payroll for {day[:7]} is already final, so attendance for that month is locked.")
    existing = {a["employee_id"]: a for a in store.select("attendance", {"business_id": bid, "day": day})}
    n = 0
    for e in entries:
        emp = store.get("hr_employees", e["employee_id"])
        if not emp or emp["business_id"] != bid:
            continue
        status = e.get("status", "present")
        if status not in STATUSES:
            raise BusinessError(f"Unknown status '{status}'.")
        ot = max(float(e.get("overtime_hours") or 0), 0)
        if ot > 16:
            raise BusinessError("Overtime above 16 hours in a day is not allowed.")
        data = dict(status=status, overtime_hours=ot, note=e.get("note"))
        if e["employee_id"] in existing:
            store.update("attendance", existing[e["employee_id"]]["id"], data)
        else:
            store.insert("attendance", dict(business_id=bid, employee_id=e["employee_id"], day=day, **data))
        n += 1
    services.trail(store, user, "attendance", "hr_attendance", day, f"{n} marked")
    return n


def services_locked(store: Store, bid: str, month: str) -> bool:
    return any(r["status"] == "final" for r in store.select("payroll_runs", {"business_id": bid, "month": month}))


def day_sheet(store: Store, bid: str, day: str) -> list[dict]:
    marks = {a["employee_id"]: a for a in store.select("attendance", {"business_id": bid, "day": day})}
    return [dict(employee_id=e["id"], name=e["full_name"], designation=e.get("designation"),
                 status=marks.get(e["id"], {}).get("status"), overtime_hours=marks.get(e["id"], {}).get("overtime_hours", 0),
                 note=marks.get(e["id"], {}).get("note"))
            for e in store.select("hr_employees", {"business_id": bid, "active": True}, order_by="full_name")]


def month_summary(store: Store, bid: str, month: str) -> list[dict]:
    out = {e["id"]: dict(employee_id=e["id"], name=e["full_name"], present=0, absent=0, leave=0, half_day=0, late=0, overtime_hours=0.0)
           for e in store.select("hr_employees", {"business_id": bid, "active": True})}
    for a in store.select("attendance", {"business_id": bid}):
        if a["day"][:7] == month and a["employee_id"] in out:
            o = out[a["employee_id"]]
            o[a["status"]] += 1
            o["overtime_hours"] += a["overtime_hours"]
    return sorted(out.values(), key=lambda r: r["name"])


def calc_line(emp: dict, month: str, att: list[dict], bonus: float = 0, advance: float = 0) -> dict:
    y, m = int(month[:4]), int(month[5:7])
    dim = calendar.monthrange(y, m)[1]
    base = float(emp["monthly_salary"])
    rate = base / dim
    absent = sum(1 for a in att if a["status"] == "absent") + 0.5 * sum(1 for a in att if a["status"] == "half_day")
    leave = sum(1 for a in att if a["status"] == "leave")
    ot_h = sum(a["overtime_hours"] for a in att)
    deduction = round(rate * absent, 2)
    ot_pay = round(ot_h * (rate / 8) * 2, 2)
    net = round(base - deduction + ot_pay + bonus - advance, 2)
    return dict(employee_id=emp["id"], name=emp["full_name"], base_salary=base, days_in_month=dim, absent_days=absent,
                paid_leave_days=leave, overtime_hours=ot_h, deduction=deduction, overtime_pay=ot_pay, bonus=bonus,
                advance=advance, net=max(net, 0.0))


def prepare_payroll(store: Store, user: dict, month: str) -> dict:
    """Create (or rebuild) the draft payroll for a month from attendance. Bonus/advance entered earlier are kept."""
    bid = user["business_id"]
    if services_locked(store, bid, month):
        raise BusinessError(f"Payroll for {month} is already final.")
    run = next(iter(store.select("payroll_runs", {"business_id": bid, "month": month})), None) or \
        store.insert("payroll_runs", dict(business_id=bid, month=month, created_by=user["id"]))
    old = {l["employee_id"]: l for l in store.select("payroll_lines", {"run_id": run["id"]})}
    att_all = [a for a in store.select("attendance", {"business_id": bid}) if a["day"][:7] == month]
    for emp in store.select("hr_employees", {"business_id": bid, "active": True}):
        line = calc_line(emp, month, [a for a in att_all if a["employee_id"] == emp["id"]],
                         old.get(emp["id"], {}).get("bonus", 0), old.get(emp["id"], {}).get("advance", 0))
        if emp["id"] in old:
            store.update("payroll_lines", old[emp["id"]]["id"], line)
        else:
            store.insert("payroll_lines", dict(business_id=bid, run_id=run["id"], **line))
    return payroll_view(store, bid, month)


def set_adjustment(store: Store, user: dict, month: str, employee_id: str, bonus: float, advance: float, note: str | None) -> dict:
    bid = user["business_id"]
    if services_locked(store, bid, month):
        raise BusinessError(f"Payroll for {month} is already final.")
    if bonus < 0 or advance < 0:
        raise BusinessError("Bonus and advance cannot be negative.")
    run = next(iter(store.select("payroll_runs", {"business_id": bid, "month": month})), None)
    line = next((l for l in store.select("payroll_lines", {"run_id": run["id"]}) if l["employee_id"] == employee_id), None) if run else None
    emp = store.get("hr_employees", employee_id)
    if not line or not emp:
        raise BusinessError("Prepare the payroll for this month first.")
    att = [a for a in store.select("attendance", {"business_id": bid, "employee_id": employee_id}) if a["day"][:7] == month]
    store.update("payroll_lines", line["id"], {**calc_line(emp, month, att, bonus, advance), "note": note})
    return payroll_view(store, bid, month)


def payroll_view(store: Store, bid: str, month: str) -> dict:
    run = next(iter(store.select("payroll_runs", {"business_id": bid, "month": month})), None)
    if not run:
        return dict(month=month, status="none", lines=[], total_net=0)
    lines = sorted(store.select("payroll_lines", {"run_id": run["id"]}), key=lambda l: l["name"])
    return dict(id=run["id"], month=month, status=run["status"], lines=lines, total_net=round(sum(l["net"] for l in lines), 2))


def finalize(store: Store, user: dict, month: str) -> dict:
    """Lock the month and record the total as a 'Payroll' expense for the CEO's profit figures."""
    bid = user["business_id"]
    view = payroll_view(store, bid, month)
    if view["status"] == "none" or not view["lines"]:
        raise BusinessError("Prepare the payroll first.")
    if view["status"] == "final":
        raise BusinessError("This payroll is already final.")
    if month > date.today().strftime("%Y-%m"):
        raise BusinessError("You cannot finalize a future month.")
    store.update("payroll_runs", view["id"], dict(status="final", total_net=view["total_net"]))
    store.insert("fixed_expenses", dict(business_id=bid, category="Payroll", amount=view["total_net"], units_consumed=0,
                                        billing_month=month + "-01", uploaded_by=user["id"]))
    services.notify(store, bid, f"Payroll for {month} is final", f"Total net pay: {view['total_net']:,.2f}", roles=("hr_manager",))
    services.trail(store, user, "finalize", "payroll", view["id"], f"{month} {view['total_net']:g}")
    return payroll_view(store, bid, month)
