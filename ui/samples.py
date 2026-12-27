"""Small synthetic input examples, in the exact shapes accepted by the loaders.

Embedded download links also work in saved dashboards without a live server.
"""

import base64
import csv
import io
from functools import lru_cache

SAMPLE_NAMES: dict[str, str] = {
    "config": "config-sample.xlsx",
    "secondary": "sec_sales-sample.xlsx",
    "hierarchy": "PH_FG.xlsx",
    "shelflife": "Product Shelflife Report-sample.csv",
    "company_stock": "zfsne-sample.xlsx",
    "company_primary": "Mode_Pri-sample.xlsx",
}


def live_downloads() -> dict[str, dict[str, str]]:
    """Lightweight server-relative download descriptors; never imports openpyxl or polars."""
    return {
        slot: {"name": name, "href": f"api/samples/{slot}"}
        for slot, name in SAMPLE_NAMES.items()
    }


def _workbook(headers: list[str], rows: list[list], *, config: bool = False) -> bytes:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Sheet1"
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    for column, cell in enumerate(sheet[1], start=1):
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="245548")
        cell.comment = Comment("Synthetic example. Keep this header; replace example rows with your own data.", "FSNE")
        sheet.column_dimensions[get_column_letter(column)].width = max(20, len(str(cell.value)) + 3)
    sheet.freeze_panes = "A2"
    if config:
        sheet.add_table(Table(displayName="config_table", ref="A1:B2"))
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


@lru_cache(maxsize=1)
def files() -> dict[str, tuple[str, bytes, str]]:
    """slot -> (download filename, contents, MIME type); never use business data."""
    from src.soh_db import COLUMNS

    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    config = _workbook(["variable", "value"], [["starting_date", "2026-09-30"]], config=True)
    hierarchy = _workbook(
        ["material_code", "material_desc", "volume", "parent_material_code"],
        [[1001, "Example product 100 ml", 100, 1000], [1002, "Example product 200 ml", 200, 1000]],
    )
    secondary = _workbook(
        ["Month-Year", "area_name (city)", "material_code", "parent_material_code", "BATCH_NBR", "sec_vol_kl_mth (billwise)"],
        [[f"2026-{month:02d}-01", "Example Town", code, 1000, batch, volume]
         for month in (6, 7, 8) for code, batch, volume in ((1001, "EXAMPLE-A", 0.2), (1002, "EXAMPLE-B", 0.3))],
    )
    csv_stream = io.StringIO(newline="")
    writer = csv.DictWriter(csv_stream, fieldnames=COLUMNS)
    writer.writeheader()
    for code, batch, size, quantity in ((1001, "EXAMPLE-A", 100, 10000), (1002, "EXAMPLE-B", 200, 5000)):
        row: dict[str, str | int | float] = dict.fromkeys(COLUMNS, 0)
        row.update({
            "Distributor code": 101, "Distributor Name": "Example distributor", "Brand Name": "Example brand",
            "Material Code": code, "Child Sku": f"Example product {size} ml", "Pack Size": size,
            "Batch code": batch, "Primary First Date": "2026-06-01", "Primary Latest Date": "2026-08-01",
            "Expiry Date": "2027-08-30", "Closing Stock": 1.0, "Primary Sales": 0.2, "Secondary Sales": 0.1,
            "Expiry Slab": "> 10M", "Town": "Example Town", "KL per unit": size / 1_000_000,
            "NOS": quantity, "CS": 10, "Shelf Life (DAYS)": 730, "Shelf Life (Months)": 24,
            "DB Landing value": quantity * (50 if code == 1001 else 90),
        })
        writer.writerow(row)
    company_stock = _workbook(
        [
            "Depot", "Depot Name", "Region", "Material Code", "Material Description",
            "Category", "Brand", "Sub Brand", "Unit", "Division", "Storage Loc.", "Batch",
            "Unrestricted", "In Quality", "Returns", "Blocked", "GIT Stock",
            "Total Stock", "Volume", "Value", "Total Value", "SLED/BBD", "Actual BBD",
            "MFG", "Status M+1",
        ],
        [
            [
                "DBBE", "EXAMPLE DEPOT", "", 1001, "Example product 100 ml",
                "OIL", "EXAMPLE_BRAND", "", 0.00010, "IBG", "MA01", "EXAMPLE-A",
                5000, 0, 0, 0, 0,
                5000, 0.5, 45.0, 225000.0, "30.08.2027", 18,
                "01/03/2026", "Fresh",
            ],
            [
                "DB27", "EXAMPLE DEPOT 2", "", 1002, "Example product 200 ml",
                "OIL", "EXAMPLE_BRAND", "", 0.00020, "IBG", "MA01", "EXAMPLE-B",
                2000, 0, 0, 0, 500,
                2500, 0.5, 85.0, 212500.0, "30.04.2027", 18,
                "01/11/2025", "Slow Moving",
            ],
        ],
    )
    _mon_abbr = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    pri_rows = []
    yr, mo = 2024, 9
    for _ in range(24):
        fy = f"FY {yr + 1}" if mo >= 4 else f"FY {yr}"
        fy_mo = mo - 3 if mo >= 4 else mo + 9
        pri_rows.append([1000, fy, fy_mo, f"{_mon_abbr[mo - 1]}-{yr}", 0.85])
        mo += 1
        if mo > 12:
            mo = 1
            yr += 1
    company_primary = _workbook(
        ["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"],
        pri_rows,
    )
    return {
        "config": ("config-sample.xlsx", config, xlsx),
        "secondary": ("sec_sales-sample.xlsx", secondary, xlsx),
        "hierarchy": ("PH_FG.xlsx", hierarchy, xlsx),
        "shelflife": ("Product Shelflife Report-sample.csv", csv_stream.getvalue().encode("utf-8"), "text/csv"),
        "company_stock": ("zfsne-sample.xlsx", company_stock, xlsx),
        "company_primary": ("Mode_Pri-sample.xlsx", company_primary, xlsx),
    }


@lru_cache(maxsize=1)
def downloads() -> dict[str, dict[str, str]]:
    return {
        slot: {"name": name, "href": f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}"}
        for slot, (name, content, mime) in files().items()
    }
