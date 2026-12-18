    def test_negated_closed_is_ignored(self):
        self.assertEqual(states("Рух греблею ДніпроГЕС не перекрито."), {})
        self.assertEqual(states("Проїзд Арковим мостом не було закрито."), {})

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
