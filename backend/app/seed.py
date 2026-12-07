"""Demo data for the "[Load Demo Trial Data]" button.

The timeline deliberately contains problems (a price spike, a below-cost sale,
overdue invoices, a freight spike, a utility spike, wastage, a stock mismatch
and repeated app errors) so every audit bot has something to find.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import security, services
from .store import Store


def _ts(days_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago, hours=1)).isoformat()


def _day(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


def load_demo_data(store: Store, business_id: str, ceo: dict) -> dict:
    bid = business_id
    staff = {}
    for role, label in (("finance_manager", "Fatima (Finance)"), ("warehouse_manager", "Waqar (Warehouse)"),
                        ("sales_staff", "Sana (Sales)")):
        email = f"{role}.{bid[:6]}@demo.local"
        staff[role] = store.insert("users", dict(
            business_id=bid, full_name=label, email=email, role=role,
            password_hash=security.hash_secret("demo1234")))

    def party(kind: str, name: str, loc: str, credit: int = 0) -> None:
        store.insert("parties", dict(business_id=bid, party_type=kind, name=name, location=loc, credit_days=credit))

    for n, l in (("Al-Noor Yarn Traders", "Faisalabad"), ("Karachi Dyes Co", "Karachi"),
                 ("Lahore Fabrics", "Lahore"), ("Sindh Packaging", "Karachi"), ("Gulshan Colors", "Karachi")):
        party("supplier", n, l)
    for n, l, c in (("City Garments", "Karachi", 30), ("Retail Hub", "Lahore", 30),
                    ("Export House", "Faisalabad", 30), ("Metro Stores", "Karachi", 0)):
        party("customer", n, l, c)

    def product(ptype, name, unit, moq, rack, brand=None, sale=0):
        return store.insert("products", dict(business_id=bid, product_type=ptype, name=name, unit=unit,
                                             moq_threshold=moq, warehouse_rack=rack, brand_company=brand,
                                             sale_price=sale))

    yarn = product("raw_material", "Cotton Yarn", "kg", 200, "Rack-A1", "Premier Mills")
    dye = product("raw_material", "Dye Blue", "kg", 100, "Rack-B2", "ColorTech")
    poly = product("raw_material", "Polyester Fabric", "meters", 150, "Rack-A3")
    carton = product("raw_material", "Packaging Cartons", "units", 500, "Rack-C1")
    tshirt = product("finished_good", "T-Shirt Basic", "units", 150, "Rack-F1", sale=700)
    jeans = product("finished_good", "Denim Jeans", "units", 50, "Rack-F2", sale=1500)

    user = ceo  # the CEO records everything in the demo

    def deal(days_ago, otype, partner, loc, lines, **kw):
        return services.create_deal(store, user, dict(
            order_type=otype, partner_name=partner, partner_location=loc,
            items=[dict(product_id=p["id"], quantity=q, unit_price=r) for p, q, r in lines], **kw),
            created_at=_ts(days_ago))

    def produce(days_ago, uses, output, out_qty, cost, batch):
        for prod, qty in uses:
            fresh = store.get("products", prod["id"])
            services.add_movement(store, bid, fresh, -qty, "production_use", None, None, "Production run",
                                  user["id"], _ts(days_ago))
        fresh = store.get("products", output["id"])
        services.add_movement(store, bid, fresh, out_qty, "production_output", batch, None, "Production output",
                              user["id"], _ts(days_ago))
        store.update("products", output["id"], {"cost_price": cost})

    deal(120, "purchase_order", "Al-Noor Yarn Traders", "Faisalabad", [(yarn, 500, 800)],
         logistics_type="outsourced", logistics_cost=5000, payment_method="bank_transfer")
    deal(115, "purchase_order", "Karachi Dyes Co", "Karachi", [(dye, 100, 1500)], payment_method="bank_transfer")
    deal(115, "purchase_order", "Lahore Fabrics", "Lahore", [(poly, 800, 300)], payment_method="cheque")
    deal(115, "purchase_order", "Sindh Packaging", "Karachi", [(carton, 2000, 25)], payment_method="cash")
    produce(110, [(yarn, 300), (dye, 30), (carton, 1300)], tshirt, 3000, 450, "BATCH-PROD-001")
    produce(108, [(poly, 600)], jeans, 1000, 1100, "BATCH-PROD-002")
    deal(90, "sale_invoice", "Export House", "Faisalabad", [(jeans, 200, 1500)], payment_method="credit",
         amount_paid=150000, due_date=_day(60))
    deal(75, "purchase_order", "Al-Noor Yarn Traders", "Faisalabad", [(yarn, 400, 810)],
         logistics_type="outsourced", logistics_cost=4000, payment_method="bank_transfer")
    deal(60, "sale_invoice", "City Garments", "Karachi", [(tshirt, 800, 700)], payment_method="cash",
         logistics_type="in_house", logistics_cost=2500)
    deal(45, "sale_invoice", "Retail Hub", "Lahore", [(tshirt, 500, 720)], payment_method="credit",
         amount_paid=0, due_date=_day(15))
    deal(40, "purchase_order", "Al-Noor Yarn Traders", "Faisalabad", [(yarn, 300, 805)],
         logistics_type="outsourced", logistics_cost=3000, payment_method="bank_transfer")
    # raw material wastage inside the last 30 days
    fresh = store.get("products", yarn["id"])
    services.add_movement(store, bid, fresh, -400, "production_use", None, None, "Production run", user["id"], _ts(25))
    services.add_movement(store, bid, fresh, -40, "wastage", None, None, "Spoiled in storage", user["id"], _ts(25))
    deal(20, "sale_invoice", "Export House", "Faisalabad", [(jeans, 400, 1550)], payment_method="bank_transfer")
    deal(10, "sale_invoice", "Metro Stores", "Karachi", [(tshirt, 100, 380)], payment_method="cash")  # below cost
    deal(6, "sale_invoice", "City Garments", "Karachi", [(tshirt, 600, 710)], payment_method="cash")
    deal(5, "purchase_order", "Al-Noor Yarn Traders", "Faisalabad", [(yarn, 300, 920)],  # price + freight spike
         logistics_type="outsourced", logistics_cost=4500, payment_method="credit", amount_paid=0)
    deal(3, "rfq_quote", "Karachi Dyes Co", "Karachi", [(dye, 100, 1650)])
    deal(3, "rfq_quote", "Gulshan Colors", "Karachi", [(dye, 100, 1420)])

    # utilities: last 3 months, with a spike in the latest month
    def month_start(back: int) -> date:
        y, m = date.today().year, date.today().month - back
        while m < 1:
            m, y = m + 12, y - 1
        return date(y, m, 1)

    for months_back, elec, kwh, fuel in ((3, 40000, 4100, 15000), (2, 42000, 4200, 15500), (1, 55000, 4900, 22000)):
        first = month_start(months_back)
        for cat, amt, units in (("Electricity", elec, kwh), ("Fuel", fuel, fuel / 270), ("Rent", 20000, 0),
                                ("Salaries", 60000, 0), ("Water", 3000, 0)):
            store.insert("fixed_expenses", dict(
                business_id=bid, category=cat, amount=amt, units_consumed=round(units, 1),
                billing_month=first.isoformat(), uploaded_by=staff["finance_manager"]["id"]))

    # a manual stock edit nobody recorded -> warehouse audit finds a mismatch
    poly_now = store.get("products", poly["id"])
    store.update("products", poly["id"], {"current_stock": poly_now["current_stock"] - 25})

    # repeated front-end crash in the last day -> software error monitor
    for i in range(6):
        store.insert("app_errors", dict(
            business_id=bid, source="frontend", message="TypeError: Cannot read properties of undefined (reading 'name')",
            stack="at WarehouseScreen.render", context="Warehouse screen, rack list", created_at=_ts(0)))

    return dict(
        products=6, demo_users=[dict(role=r, email=u["email"], password="demo1234") for r, u in staff.items()])
