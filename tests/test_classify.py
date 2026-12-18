import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import scraper as S


def states(text):
    return {k: v["state"] for k, v in S.classify(text).items()}


class Classify(unittest.TestCase):
    def test_dam_closed_with_detour(self):
        self.assertEqual(
            states("Рух транспорту греблею ДніпроГЕС перекрито в обох напрямках. "
                   "Об'їхати можна через Арковий міст, Вантовий міст і міст імені Преображенського."),
            {"dniproges": "closed"})

    def test_detour_bridges_not_marked(self):
        self.assertEqual(
            states("Через наслідки удару рух Вантовим мостом тимчасово перекрили, "
                   "а об'їзд організували через Арковий міст, греблю ДніпроГЕС та міст імені Преображенського."),
            {"cable_bridge": "closed"})

    def test_screenshot_article(self):
        # Арковий міст згадано лише в заголовку про об'їзд — статус не міняємо
        r = states("Об’їзд Аркового мосту, відключення світла й обстріли: як працює транспорт Запоріжжя 18 грудня. "
                   "Сьогодні, 18 грудня, громадський транспорт у Запоріжжі курсуватиме зі змінами — "
                   "через закритий проїзд греблею ДніпроГЕС.")
        self.assertNotIn("arched_bridge", r)
        self.assertEqual(r.get("dniproges"), "closed")

    def test_mixed_states_one_message(self):
        self.assertEqual(
            states("Транспорт знову пустили мостом імені Преображенського, Балковим та Арковим мостами, "
                   "а гребля ДніпроГЕС і Вантовий міст залишилися закритими в обох напрямках."),
            {"preobrazhensky": "open", "beam_bridge": "open", "arched_bridge": "open",
             "dniproges": "closed", "cable_bridge": "closed"})

    def test_all_bridges(self):
        self.assertEqual(
            states("Повністю перекрито рух усіма мостами та греблею ДніпроГЕС."),
            {k: "closed" for k, _, _ in S.OBJECTS})

    def test_partial(self):
        self.assertEqual(
            states("Рух вантовим мостом і мостом Преображенського в напрямку Хортиці обмежено."),
            {"cable_bridge": "partial", "preobrazhensky": "partial"})

    def test_restored(self):
        self.assertEqual(states("Рух мостом імені Преображенського відновлено."),
                         {"preobrazhensky": "open"})

    def test_without_restrictions_is_open(self):
        self.assertEqual(states("Греблею рух відкрито без обмежень."), {"dniproges": "open"})

    def test_order_inside_message(self):
        self.assertEqual(states("Греблю перекрито.\nРух греблею відновлено.")["dniproges"], "open")

    def test_negated_closed_is_ignored(self):
        self.assertEqual(states("Рух греблею ДніпроГЕС не перекрито."), {})
        self.assertEqual(states("Проїзд Арковим мостом не було закрито."), {})

    def test_ignored(self):
        for t in [
            "Про відновлення руху повідомимо додатково.",
            "11 грудня рух транспорту через греблю ДніпроГЕС буде перекрито в обох напрямках.",
            "Можуть тимчасово перекривати рух мостами та греблею ДніпроГЕС.",
            "Заборонено проїзд транзитного вантажного автотранспорту греблею ДніпроГЕС.",
        ]:
            self.assertEqual(states(t), {}, t)


class LastKnown(unittest.TestCase):
    def test_status_persists_without_new_posts(self):
        prev = {"last_known": {"state": "closed", "text": "t", "time": "18.12.2026 07:06",
                               "ts": "2026-12-18T05:06:00+00:00", "source": "s", "url": "u"},
                "posts": []}
        r = S.determine_bridge([], "dniproges", prev, {})
        self.assertEqual(r["status"], "closed")
        self.assertEqual(r["last_known"]["time"], "18.12.2026 07:06")

    def test_partial_status_persists_in_determine_bridge(self):
        prev = {
            "last_known": {
                "state": "partial",
                "text": "Обмежено рух",
                "time": "18.12.2026 10:00",
                "ts": "2026-12-18T08:00:00+00:00",
                "source": "@zaborzp",
                "url": "https://t.me/s/zaborzp",
            },
            "posts": [],
        }
        res = S.determine_bridge([], "cable_bridge", prev, {})
        self.assertEqual(res["status"], "partial")

    def test_newer_post_replaces(self):
        prev = {"last_known": {"state": "closed", "ts": "2026-12-18T05:06:00+00:00"}, "posts": []}
        post = {"text": "Греблю відкрито.", "raw": "Греблю відкрито.", "source": "s", "url": "u",
                "time": datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)}
        r = S.determine_bridge([post], "dniproges", prev, {})
        self.assertEqual(r["status"], "open")

    def test_older_post_does_not_override(self):
        prev = {"last_known": {"state": "closed", "ts": "2026-12-18T09:00:00+00:00"}, "posts": []}
        post = {"text": "Греблю відкрито.", "raw": "Греблю відкрито.", "source": "s", "url": "u",
                "time": datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)}
        self.assertEqual(S.determine_bridge([post], "dniproges", prev, {})["status"], "closed")


if __name__ == "__main__":
    unittest.main()
