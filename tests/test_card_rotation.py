from app.config import load_config, slideshow_cards

def _cfg(tmp_path, text=None):
    p = tmp_path / "c.yaml"
    if text is not None: p.write_text(text)
    return load_config(str(p))

def test_default_cards(tmp_path):
    assert slideshow_cards(_cfg(tmp_path)) == ["week", "month", "briefing"]
    assert slideshow_cards(_cfg(tmp_path, "slideshow:\n  seconds_per_photo: 20\n")) == ["week", "month", "briefing"]

def test_custom_unknown_and_empty(tmp_path, caplog):
    assert slideshow_cards(_cfg(tmp_path, "slideshow:\n  cards: [Briefing, week, agenda, month]\n")) == ["briefing", "week", "month"]
    assert "agenda" in caplog.text
    assert slideshow_cards(_cfg(tmp_path, "slideshow:\n  cards: []\n")) == []
    assert slideshow_cards(_cfg(tmp_path, "slideshow:\n  cards: week, month\n")) == ["week", "month"]
    assert slideshow_cards(_cfg(tmp_path, "slideshow:\n  cards: 5\n")) == ["week", "month", "briefing"]

def test_photos_api_exposes_cards(tmp_path):
    from app.server import create_app
    cfg = _cfg(tmp_path, "slideshow:\n  cards: [month, briefing]\n"); cfg["mock"] = True; cfg["drive"]["cache_dir"] = str(tmp_path / "c")
    c = create_app(cfg, start_background=False).test_client()
    assert c.get("/api/photos").get_json()["options"]["cards"] == ["month", "briefing"]
    cfg = load_config("/nonexistent"); cfg["mock"] = True; cfg["drive"]["cache_dir"] = str(tmp_path / "d")
    assert create_app(cfg, start_background=False).test_client().get("/api/photos").get_json()["options"]["cards"] == ["week", "month", "briefing"]
