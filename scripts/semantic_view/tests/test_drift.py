import drift

YAML_V1 = "name: SV_SALES\nmetrics:\n  - name: net_sales\n"
YAML_V2 = "name: SV_SALES\nmetrics:\n  - name: net_sales\n  - name: profit\n"


def _deployed(yaml_text, digest):
    return drift.Deployed(definition_yaml=yaml_text, definition_hash=digest, deployed_at="2026-12-01 09:00:00 +09:00", git_sha="abc123", run_url=None)


def _current(yaml_text, digest, owner="DBT_DEPLOY"):
    return drift.Current(definition_yaml=yaml_text, definition_hash=digest, owner=owner)


def test_台帳と同じならドリフトなし():
    findings = drift.detect({"DB.S.SV_SALES": _current(YAML_V1, "h1")}, {"DB.S.SV_SALES": _deployed(YAML_V1, "h1")}, "DBT_DEPLOY")
    assert findings == []


def test_定義が変わっていたら差分を出す():
    findings = drift.detect({"DB.S.SV_SALES": _current(YAML_V2, "h2")}, {"DB.S.SV_SALES": _deployed(YAML_V1, "h1")})
    assert [f.kind for f in findings] == ["DRIFTED"]
    assert "+  - name: profit" in findings[0].diff


def test_台帳に無い_semantic_view():
    findings = drift.detect({"DB.S.SV_NEW": _current(YAML_V1, "h1")}, {})
    assert [f.kind for f in findings] == ["UNTRACKED"]


def test_消された_semantic_view():
    findings = drift.detect({}, {"DB.S.SV_SALES": _deployed(YAML_V1, "h1")})
    assert [f.kind for f in findings] == ["MISSING"]


def test_所有者が人のロールに変わっていたら知らせる():
    findings = drift.detect(
        {"DB.S.SV_SALES": _current(YAML_V1, "h1", owner="DEVELOPER")},
        {"DB.S.SV_SALES": _deployed(YAML_V1, "h1")},
        expected_owner="dbt_deploy",
    )
    assert [f.kind for f in findings] == ["OWNER"]


def test_レポート():
    findings = drift.detect({"DB.S.SV_SALES": _current(YAML_V2, "h2")}, {"DB.S.SV_SALES": _deployed(YAML_V1, "h1")})
    markdown = drift.report_markdown("DB.S", findings, 1)
    assert "| DB.S.SV_SALES | DRIFTED |" in markdown
    assert "```diff" in markdown
    assert "✅" in drift.report_markdown("DB.S", [], 1)
