from pathlib import Path

import pytest

from gtm import draft, prompts
from gtm.db import connect


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_HOME", str(tmp_path / "gtm"))
    return connect()


def test_default_prompt_matches_legacy_structure(conn):
    shipped_dir = Path(draft.__file__).parent / "guides"
    post_guide_snippet = (shipped_dir / "post_guide.md").read_text().splitlines()[0].strip()
    viral_snippet = (shipped_dir / "x_viral_idea_posts.md").read_text().splitlines()[0].strip()
    philosophy_snippet = "Jay Yang's philosphy for X"

    out = prompts.assemble_prompt("built a prompt engine today", conn, max_posts=4, history="older work")

    assert post_guide_snippet in out
    assert viral_snippet in out
    assert philosophy_snippet not in out
    assert draft.DEFAULT_STYLE in out
    assert "=== AUTHOR'S EXTRA RULES" in out
    rules_section = out.split("=== AUTHOR'S EXTRA RULES")[1].split("=== PAST POSTS")[0]
    assert "(none)" in rules_section
    assert "built a prompt engine today" in out
    assert "older work" in out
    assert "Propose up to 4 posts" in out
    assert out.index("=== POST GUIDE") < out.index("=== MATERIAL") < out.index("=== TASK ===")
    assert out.rstrip().endswith('"why":"one line on why this could land"}]}')


def test_main_template_save_and_reset(conn, tmp_path):
    initial = prompts.get_main_template()
    assert initial["is_default"] is True
    assert initial["template"] == prompts.DEFAULT_PROMPT_TEMPLATE
    assert initial["placeholders"] == prompts.PLACEHOLDERS

    custom_tpl = "CUSTOM HEADER\nSTYLE={{style}}\nRULES={{rules}}\nMAT={{material}}\nMAX={{max_posts}}"
    saved = prompts.save_main_template(custom_tpl)
    assert saved["is_default"] is False
    assert saved["template"] == custom_tpl
    assert (tmp_path / "gtm" / "prompt_template.md").read_text() == custom_tpl
    assert prompts.get_main_template()["is_default"] is False

    assembled = prompts.assemble_prompt("my recent work", conn, max_posts=5)
    assert assembled.startswith("CUSTOM HEADER\n")
    assert "my recent work" in assembled
    assert "MAX=5" in assembled

    reset = prompts.reset_main_template()
    assert reset["is_default"] is True
    assert reset["template"] == prompts.DEFAULT_PROMPT_TEMPLATE
    assert not (tmp_path / "gtm" / "prompt_template.md").exists()


def test_list_guides_and_toggle_shipped(conn):
    guides = prompts.list_guides()
    by_id = {g["id"]: g for g in guides}

    assert set(by_id.keys()) == {
        "shipped:post_guide.md",
        "shipped:x_viral_idea_posts.md",
        "shipped:twitter_philosophy.md",
        "home:style.md",
        "home:rules.md",
    }
    assert by_id["shipped:post_guide.md"]["enabled"] is True
    assert by_id["shipped:x_viral_idea_posts.md"]["enabled"] is True
    assert by_id["shipped:twitter_philosophy.md"]["enabled"] is False
    assert by_id["home:style.md"]["enabled"] is True
    assert by_id["home:rules.md"]["enabled"] is True

    required_keys = {"id", "name", "source", "slot", "enabled", "order", "overridden", "chars", "updated_at"}
    for g in guides:
        assert required_keys.issubset(g.keys())

    assert "Jay Yang's philosphy for X" not in prompts.assemble_prompt("mat", conn)

    updated = prompts.update_guide("shipped:twitter_philosophy.md", enabled=True)
    assert updated["enabled"] is True
    assert "Jay Yang's philosphy for X" in prompts.assemble_prompt("mat", conn)


def test_shipped_guide_override_and_reset(conn, tmp_path):
    pkg_file = Path(draft.__file__).parent / "guides" / "post_guide.md"
    original_pkg_content = pkg_file.read_text()

    updated = prompts.update_guide("shipped:post_guide.md", content="CUSTOM GUIDE")
    assert updated["overridden"] is True
    assert updated["content"] == "CUSTOM GUIDE"
    assert (tmp_path / "gtm" / "guides" / "post_guide.md").read_text() == "CUSTOM GUIDE"
    assert pkg_file.read_text() == original_pkg_content

    assembled = prompts.assemble_prompt("mat", conn)
    assert "CUSTOM GUIDE" in assembled
    assert "Give more to the \"attention pie\"" not in assembled

    reset = prompts.reset_guide("shipped:post_guide.md")
    assert reset["overridden"] is False
    assert reset["content"] == original_pkg_content
    assert not (tmp_path / "gtm" / "guides" / "post_guide.md").exists()


def test_custom_guide_crud_and_validation(conn, tmp_path):
    created = prompts.create_guide("hooks.md", "Use numbers", slot="rules")
    assert created["id"] == "custom:hooks.md"
    assert created["source"] == "custom"
    assert created["slot"] == "rules"
    assert created["enabled"] is True
    assert created["content"] == "Use numbers"
    assert (tmp_path / "gtm" / "guides" / "hooks.md").read_text() == "Use numbers"

    assembled = prompts.assemble_prompt("mat", conn)
    rules_section = assembled.split("=== AUTHOR'S EXTRA RULES")[1].split("=== PAST POSTS")[0]
    assert "Use numbers" in rules_section

    fetched = prompts.get_guide("custom:hooks.md")
    assert fetched["content"] == "Use numbers"

    prompts.delete_guide("custom:hooks.md")
    assert not (tmp_path / "gtm" / "guides" / "hooks.md").exists()
    with pytest.raises(KeyError):
        prompts.get_guide("custom:hooks.md")

    with pytest.raises(ValueError):
        prompts.delete_guide("shipped:post_guide.md")
    with pytest.raises(ValueError):
        prompts.delete_guide("home:style.md")
    with pytest.raises(KeyError):
        prompts.delete_guide("custom:does_not_exist.md")

    for bad_name in ("../evil.md", "a/b.md", "notes.txt", "", ".hidden.md", "sub\\file.md"):
        with pytest.raises(ValueError):
            prompts.create_guide(bad_name, "content")

    with pytest.raises(ValueError):
        prompts.create_guide("valid.md", "content", slot="invalid_slot")

    prompts.create_guide("dup.md", "first")
    with pytest.raises(ValueError):
        prompts.create_guide("dup.md", "second")

    with pytest.raises(ValueError):
        prompts.create_guide("post_guide.md", "collides with shipped")


def test_error_handling_and_safe_placeholder_rendering(conn):
    with pytest.raises(KeyError):
        prompts.get_guide("custom:missing.md")
    with pytest.raises(KeyError):
        prompts.update_guide("custom:missing.md", enabled=False)
    with pytest.raises(ValueError):
        prompts.update_guide("home:rules.md", slot="bogus")
    with pytest.raises(ValueError):
        prompts.reset_guide("home:rules.md")

    # Untrusted material containing {{rules}} must not expand the placeholder
    prompts.update_guide("home:rules.md", content="SECRET_RULE_MARKER")
    out = prompts.assemble_prompt("literal {{rules}} in material", conn)
    material_section = out.split("=== MATERIAL (recent work) ===")[1].split("=== TASK ===")[0]
    assert "literal {{rules}} in material" in material_section
    assert "SECRET_RULE_MARKER" not in material_section
