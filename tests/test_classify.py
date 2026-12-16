import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import scraper as S


def states(text, ts="2026-12-13T21:00:00Z"):
    ev = S.classify({"text": text, "ts": ts, "url": "u", "src": "t"})
    return {(e["obj"], e["state"]) for e in ev}


class Classify(unittest.TestCase):
    def test_dam_closed_with_detour(self):
        self.assertEqual(
            states(
                "Рух транспорту греблею ДніпроГЕС перекрито в обох напрямках. "
                "Об'їхати можна через Арковий міст, Вантовий міст і міст імені Преображенського."
            ),
            {("dam", "closed")},
        )

    def test_detour_bridges_not_marked(self):
        self.assertEqual(
            states(
                "Через наслідки удару рух Вантовим мостом тимчасово перекрили, "
                "а об'їзд організували через Арковий міст, греблю ДніпроГЕС та міст імені Преображенського."
            ),
            {("cable", "closed")},
        )

    def test_mixed_states_one_message(self):
        self.assertEqual(
            states(
                "Транспорт знову пустили мостом імені Преображенського, Балковим та Арковим мостами, "
                "а гребля ДніпроГЕС і Вантовий міст залишилися закритими в обох напрямках."
            ),
            {
                ("preobr", "open"),
                ("balka", "open"),
                ("arch", "open"),
                ("dam", "closed"),
                ("cable", "closed"),
            },
        )

    def test_all_bridges(self):
        self.assertEqual(
            states("Повністю перекрито рух усіма мостами та греблею ДніпроГЕС."),
            {(o, "closed") for o, _, _ in S.OBJECTS},
        )

    def test_partial(self):
        self.assertEqual(
            states("Рух вантовим мостом і мостом Преображенського в напрямку Хортиці обмежено."),
            {("cable", "partial"), ("preobr", "partial")},
        )

    def test_restored(self):
        self.assertEqual(
            states("Рух мостом імені Преображенського відновлено."),
            {("preobr", "open")},
        )

    def test_order_inside_message(self):
        ev = S.classify(
            {"text": "Греблю перекрито.\nРух греблею відновлено.", "ts": "t", "url": "u", "src": "s"}
        )
        last = max((e for e in ev if e["obj"] == "dam"), key=lambda e: e["n"])
        self.assertEqual(last["state"], "open")

    def test_ignored(self):
        for t in [
            "Про відновлення руху повідомимо додатково.",
            "11 грудня рух транспорту через греблю ДніпроГЕС буде перекрито в обох напрямках.",
            "Можуть тимчасово перекривати рух мостами та греблею ДніпроГЕС.",
            "Заборонено проїзд транзитного вантажного автотранспорту греблею ДніпроГЕС.",
        ]:
            self.assertEqual(states(t), set(), t)


TG_REPLY = """<div class="tgme_widget_message_wrap"><div class="tgme_widget_message">
<a class="tgme_widget_message_reply"><div class="tgme_widget_message_text js-message_reply_text">Старий пост: греблю відкрито</div></a>
<div class="tgme_widget_message_text js-message_text">Греблю ДніпроГЕС перекрито<br/>в обох напрямках</div>
<a class="tgme_widget_message_date" href="https://t.me/zoda_gov_ua/69832"><time datetime="2026-12-11T08:00:00+00:00"></time></a>
</div></div>"""


class Telegram(unittest.TestCase):
    def test_reply_text(self):
        S.get = lambda url: TG_REPLY
        got, before = S._tg_page("zoda_gov_ua")
        self.assertEqual(before, 69832)
        self.assertIn("перекрито", got[0]["text"])
        self.assertNotIn("відкрито", got[0]["text"])


if __name__ == "__main__":
    unittest.main()
