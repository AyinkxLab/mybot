import asyncio
import os


def test_tui_adapts_to_screen_size(tmp_path, monkeypatch):
    monkeypatch.setenv("MYBOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MYBOT_BROWSER_DIR", str(tmp_path / "browser"))
    import tui

    monkeypatch.setattr(tui, "is_configured", lambda: True)

    async def check():
        app = tui.MybotApp()
        async with app.run_test(size=(120, 32)):
            base = app.screen_stack[0]
            assert not base.has_class("narrow")
            assert app.query_one("#sidebar").display
            assert app.query_one("#logo").display

        app = tui.MybotApp()
        async with app.run_test(size=(80, 24)):
            base = app.screen_stack[0]
            assert base.has_class("narrow")
            assert not app.query_one("#sidebar").display

        app = tui.MybotApp()
        async with app.run_test(size=(50, 18)):
            base = app.screen_stack[0]
            assert base.has_class("tiny") and base.has_class("short")
            assert not app.query_one("#logo").display
            assert app.query_one("#home-compact-logo").display
            assert not app.query_one("#status-right").display

    asyncio.run(check())
