import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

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


def _ago(hours):
    return datetime.now(timezone.utc) - timedelta(hours=hours)


class LastKnown(unittest.TestCase):
    def test_status_persists_without_new_posts(self):
        t = _ago(30)
        prev = {"last_known": {"state": "closed", "text": "t", "time": "x",
                               "ts": t.isoformat(), "source": "s", "url": "u"},
                "posts": list()}
        r = S.determine_bridge(list(), "dniproges", prev, {})
        self.assertEqual(r["status"], "unknown")  # старше STALE_HOURS
        self.assertEqual(r["last_known"]["time"], S._fmt(t))
        self.assertIn(S._fmt(t), r["note"])

    def test_fresh_closed_persists_without_new_posts(self):
        prev = {"last_known": {"state": "closed", "text": "t", "time": "x",
                               "ts": _ago(1).isoformat(), "source": "s", "url": "u"},
                "posts": list()}
        self.assertEqual(S.determine_bridge(list(), "dniproges", prev, {})["status"], "closed")

    def test_partial_status_persists(self):
        prev = {"last_known": {"state": "partial", "text": "Обмежено рух", "time": "x",
                               "ts": _ago(2).isoformat(), "source": "@z", "url": "u"},
                "posts": list()}
        self.assertEqual(S.determine_bridge(list(), "cable_bridge", prev, {})["status"], "partial")

    def test_old_post_is_not_ignored(self):
        t = _ago(48)
        post = {"text": "Греблю перекрито.", "raw": "Греблю перекрито.", "source": "s", "url": "u",
                "time": t}
        r = S.determine_bridge([post], "dniproges", dict(), {})
        self.assertEqual(r["status"], "unknown")  # давнє перекриття не видаємо за актуальне
        self.assertIn(S._fmt(t), r["note"])

    def test_no_signals_default_open_with_check_time(self):
        now = datetime.now(timezone.utc)
        r = S.determine_bridge(list(), "dniproges", dict(), {}, now)
        self.assertEqual(r["status"], "open")
        self.assertIn(S._fmt(now), r["note"])

    def test_mention_time_shown(self):
        t = _ago(3)
        post = {"text": "Про гребля ДніпроГЕС лише згадка", "raw": "Про гребля ДніпроГЕС лише згадка",
                "source": "s", "url": "u", "time": t}
        r = S.determine_bridge([post], "dniproges", dict(), {}, datetime.now(timezone.utc))
        self.assertEqual(r["mention"]["time"], S._fmt(t))

    def test_newer_post_replaces(self):
        prev = {"last_known": {"state": "closed", "ts": _ago(6).isoformat()}, "posts": list()}
        post = {"text": "Греблю відкрито.", "raw": "Греблю відкрито.", "source": "s", "url": "u",
                "time": _ago(2)}
        self.assertEqual(S.determine_bridge([post], "dniproges", prev, {})["status"], "open")

    def test_older_post_does_not_override(self):
        prev = {"last_known": {"state": "closed", "ts": _ago(2).isoformat()}, "posts": list()}
        post = {"text": "Греблю відкрито.", "raw": "Греблю відкрито.", "source": "s", "url": "u",
                "time": _ago(5)}
        self.assertEqual(S.determine_bridge([post], "dniproges", prev, {})["status"], "closed")


if __name__ == "__main__":
    unittest.main()
