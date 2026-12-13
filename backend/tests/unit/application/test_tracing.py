from job_matching.application.tracing import with_tracing


def test_tracer_keys_are_merged_without_overriding_the_run():
    base = {
        "configurable": {"thread_id": "batch:p:b"},
        "max_concurrency": 2,
        "callbacks": ["existing"],
        "metadata": {"batch_id": "b"},
    }
    extra = {
        "configurable": {"thread_id": "other"},
        "max_concurrency": 9,
        "callbacks": ["tracer"],
        "tags": ["t"],
        "metadata": {"batch_id": "x", "use_case": "start_batch"},
        "run_name": "job-matching.start_batch",
    }
    assert with_tracing(base, extra) == {
        "configurable": {"thread_id": "batch:p:b"},
        "max_concurrency": 2,
        "callbacks": ["existing", "tracer"],
        "tags": ["t"],
        "metadata": {"batch_id": "b", "use_case": "start_batch"},
        "run_name": "job-matching.start_batch",
    }
    assert base["callbacks"] == ["existing"]  # the input is not changed


def test_empty_tracer_config_leaves_the_run_as_it_was():
    base = {"configurable": {"thread_id": "batch:p:b"}}
    assert with_tracing(base, {}) == base
