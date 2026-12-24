"""
old_agent.py - versions as the Data Quality Agent left them, before it was removed. They stay readable, so the tests still need some.

    left(owner, dataset id, change)     the current table with change(table) applied, saved as the agent's version
"""


def left(owner, dataset_id, change):
    from ingestion.file_reader import read_tabular_file
    from data_cleaning.cleaning import rule_based_clean
    from storage import datasets, local_store, versions
    found = datasets.get(owner, str(dataset_id))
    table = rule_based_clean(read_tabular_file(local_store.load(found.url, owner), found.name))[0]
    return versions.add(owner, found.id, change(table), "agent", from_original=True)
