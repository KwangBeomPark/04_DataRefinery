"""Build a small synthetic database so a newcomer can see a report before using real files."""

import csv
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .customer_report import ReportDataset, save_dataset
from .engine import MartEngine
from .model import Dimension, MartModel, Measure
from .new_database import prepare_new_database, sample_csv
from .recipes import MartRecipe
from .storage import WorkspaceStore

COLUMNS = ('Month', 'Customer Code', 'Customer Name', 'Model Code', 'Product Group', 'Sales Qty', 'Net Sales', 'Material Cost')
GROUP_BY = ('Month', 'Customer Name')
_CUSTOMERS = (('C001', 'Sample Store 1'), ('C002', 'Sample Store 2'), ('C003', 'Sample Store 3'))
# Model, group, unit price, unit cost. All values are invented for this example.
_PRODUCTS = (('MODEL-A', 'TV', 200, 130), ('MODEL-B', 'Audio', 50, 30), ('MODEL-C', 'Washer', 150, 100))
_QUANTITIES = {'2026-01': (5, 8, 4, 3, 10, 2, 6, 4, 5), '2026-02': (6, 7, 5, 4, 12, 3, 5, 6, 4)}


@dataclass(frozen=True)
class Practice:
    registry: Path
    workspace: Path
    dataset: ReportDataset
    rows: tuple[tuple[str, ...], ...]


def example_rows():
    rows = []
    for month, quantities in _QUANTITIES.items():
        values = iter(quantities)
        for code, customer in _CUSTOMERS:
            for model, group, price, cost in _PRODUCTS:
                quantity = next(values)
                rows.append((month, code, customer, model, group, str(quantity),
                             f'{quantity * price}.00', f'{quantity * cost}.00'))
    return tuple(rows)


def first_total(rows):
    """Return the source rows behind the report's first line, and their Net Sales sum."""
    month, customer = min((row[0], row[2]) for row in rows)
    matching = tuple(index for index, row in enumerate(rows) if (row[0], row[2]) == (month, customer))
    values = tuple(Decimal(rows[index][COLUMNS.index('Net Sales')]) for index in matching)
    return month, customer, matching, values, sum(values)


def create_practice(folder, report_name, *, preflight=None):
    """Create the example inside ``folder`` only. The caller owns and deletes that folder."""
    folder = Path(folder).resolve()
    rows = example_rows()
    source = folder / 'example.csv'
    with source.open('x', encoding='utf-8-sig', newline='') as out:
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    model = MartModel(
        name='Example', fact_table='Example',
        dimensions=(Dimension('Customer', ('Customer Code',), ('Customer Name',)),
                    Dimension('Model', ('Model Code',), ('Product Group',))),
        measures=(Measure('Sales Qty', 'Sales Qty', scale=0, unit='qty', kind='quantity'),
                  Measure('Net Sales', 'Net Sales', precision=38, unit='USD'),
                  Measure('Material Cost', 'Material Cost', precision=38, unit='USD', kind='cost')),
        period_column='Month', row_key_columns=('Customer Code', 'Model Code'),
    )
    registry = folder / 'workspaces'
    with prepare_new_database(registry, 'Example', model, source,
                              expected_source_hash=sample_csv(source)['source_hash'], preflight=preflight) as pending:
        workspace = pending.publish()
    dataset = save_dataset(MartEngine(WorkspaceStore(workspace)), MartRecipe(
        report_name, group_by=GROUP_BY, columns=(*GROUP_BY, 'Net Sales', 'Material Cost'),
    ))
    return Practice(registry, workspace, dataset, rows)
