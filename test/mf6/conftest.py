import attrs


def _maw_strt_takes_ts() -> bool:
    from flopy4.mf6.gwf.maw import Maw

    return bool(attrs.fields_dict(Maw.Packagedata)["strt"].metadata.get("time_series"))


def print_format_word_optional() -> bool:
    """Whether the synced classes take a print format without its format
    word, as MF6 always has."""
    from flopy4.mf6.gwf import Oc

    return attrs.fields_dict(Oc.Format)["format_"].default is None


# Models that MF6 runs but whose input some released DFNs don't describe,
# with a check of the synced classes for what each model needs. Checked
# against the classes, not the MF6 version, so a model runs again once a
# release's DFNs describe it.
SPEC_GAPS = {
    "mf6/test/test020_NevilleTonkinTransient_constantMAW": (
        _maw_strt_takes_ts,
        "MAW strt is a time series, which DFNs before MF6 #2748 don't declare",
    ),
    "mf6/test/test060_gms_ets": (
        print_format_word_optional,
        "OC gives a print format without its format word, which DFNs before MF6 #3129 require",
    ),
}


def pytest_addoption(parser):
    parser.addoption(
        "--run-equivalence",
        action="store_true",
        default=False,
        help="run full MODFLOW 6 execution equivalence tests against FloPy 3",
    )


def pytest_collection_modifyitems(config, items):
    # deselect rather than skip: syrupy fails the session on snapshots
    # unused by selected tests, and a skipped test's snapshot goes unused
    unmet = {model: reason for model, (check, reason) in SPEC_GAPS.items() if not check()}
    run_equivalence = config.getoption("--run-equivalence", False)
    keep, drop = [], []
    for item in items:
        if not run_equivalence and item.get_closest_marker("equivalence"):
            drop.append(item)
            continue
        callspec = getattr(item, "callspec", None)
        model = callspec.params.get("model_name") if callspec else None
        (drop if model in unmet else keep).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep
