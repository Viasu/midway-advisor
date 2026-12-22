"""Regression tests for T28 data adapters, provenance metadata, rollback, and seed hygiene."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import history
import sync_data as sd
from engine import plan
from midway.data import (
    SCHEMA_VERSION,
    ProviderMeta,
    Visible,
    atomic_write_json,
    backup_path_for,
    clean,
    dotacounterpick,
    fetch_html,
    midwaystats,
    parse_provider_date,
    publish_snapshot,
    read_snapshot,
    sync_catalog,
    validate_snapshot,
)
from midway.data.build_priority import reference_for

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures" / "html"
MS_SNIPER_HTML = (FIXTURES / "midwaystats_sniper.html").read_text("utf8")
DP_SNIPER_HTML = (FIXTURES / "dotacounterpick_sniper.html").read_text("utf8")


class BuildPriorityTests(unittest.TestCase):
    def test_frozen_hero_coverage_and_sample_definition(self):
        heroes = {hero: reference_for(hero) for hero in sd.CAT}
        self.assertNotIn(None, heroes.values())
        self.assertEqual(sum(row["winning_builds"] for row in heroes.values()), 2629)
        self.assertEqual(sum(len(row["combos"]) for row in heroes.values()), 120)
        for hero, row in heroes.items():
            self.assertEqual(row["source_url"], f"https://midwaybuilds.me/heroes/{hero}/")
            self.assertEqual((row["date"], row["game_data"]), ("2026-12-17", "7.42a-0f3150c9"))
            self.assertEqual((len(row["items"]), len(row["antiques"]), len(row["souvenirs"])), (6, 3, 5))
            for key in ("items", "antiques"):
                shares = [item["share"] for item in row[key]]
                self.assertEqual(shares, sorted(shares, reverse=True))
                self.assertTrue(all(type(share) is int and 0 <= share <= 100 for share in shares))
            for combo in row["combos"]:
                self.assertEqual(len(combo["souvenirs"]), 2)
                self.assertTrue(2 <= combo["seen"] <= row["winning_builds"])
        self.assertIsNone(reference_for("unknown"))

    def test_loadout_is_exposed_without_reranking_the_shop(self):
        snapshot = sd.read()
        data = dict(hero="sniper", room=6, gold=1900, offers={"Ballista": 1800, "Daedalus": 1750})
        result = plan(snapshot, data)
        source = result["build_reference"]
        self.assertEqual(source["winning_builds"], 208)
        self.assertIn(dict(name="Ballista", share=25), source["antiques"])
        self.assertEqual(source["items"][0], dict(name="Daedalus", share=80))
        self.assertEqual(source["combos"][0]["seen"], 8)
        self.assertIn("Treads of Ermacor", result["catalog"])
        with patch("engine.reference_for", return_value=None):
            baseline = plan(snapshot, data)
        for key in ("targets", "choices", "picks", "reserve", "souvenir"):
            self.assertEqual(result[key], baseline[key])


class _FakeHTTPResponse:
    def __init__(self, body: bytes, final_url: str) -> None:
        self._buf = io.BytesIO(body)
        self._url = final_url

    def geturl(self) -> str:
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args) -> None:
        self._buf.close()


class ProviderFixtureTests(unittest.TestCase):
    def test_midwaystats_fixture_parsing_and_provenance(self) -> None:
        rec = midwaystats.parse_html(MS_SNIPER_HTML)
        self.assertEqual(rec["date"], "Dec 19, 2026, 4:21 PM UTC")
        self.assertEqual(rec["base"], 50.3)
        self.assertEqual(rec["sample"], 7177)
        self.assertEqual(rec["items"]["Ballista"], [17.6, 63.2])
        self.assertEqual(rec["start"]["Training Scope"], [17.1, 59.3])
        self.assertEqual(rec["aug"]["Augment Amplifier"], [43.6, 61.1])
        self.assertEqual(len(rec["skills"]), 15)
        self.assertNotIn("NotAnItem", rec["items"])

        # Provenance metadata
        self.assertEqual(rec["source"], midwaystats.SOURCE)
        self.assertEqual(rec["parser_version"], midwaystats.PARSER_VERSION)
        self.assertEqual(rec["sample_definition"], midwaystats.SAMPLE_DEFINITION)
        self.assertEqual(rec["page_date"], "Dec 19, 2026, 4:21 PM UTC")
        self.assertEqual(rec["patch"], "7.38c")

        meta = midwaystats.extract_meta(rec)
        self.assertEqual(
            meta,
            ProviderMeta(
                source="midwaystats",
                parser_version="ms-v2",
                sample_definition=midwaystats.SAMPLE_DEFINITION,
                page_date="Dec 19, 2026, 4:21 PM UTC",
                patch="7.38c",
            ),
        )

        # Without patch text, optional patch key is omitted
        no_patch_html = MS_SNIPER_HTML.replace("Patch 7.38c · ", "")
        no_patch_rec = midwaystats.parse_html(no_patch_html)
        self.assertNotIn("patch", no_patch_rec)
        self.assertIsNone(midwaystats.extract_meta(no_patch_rec).patch)

    def test_dotacounterpick_fixture_parsing_and_provenance(self) -> None:
        rec = dotacounterpick.parse_html(DP_SNIPER_HTML)
        self.assertEqual(rec["date"], "20 December 2026")
        self.assertEqual(rec["base"], 51.4)
        self.assertEqual(rec["sample"], 9067)
        self.assertEqual(rec["start"], ["Training Scope", "Zaru'Kina Cape", "Side Gunner"])
        self.assertEqual(rec["later"], ["Side Gunner", "Zaru'Kina Cape", "Flightless Tachi"])
        self.assertEqual(rec["items"]["Ballista"], [1697, 64.2])
        # "Apex Event" suffix stripped
        self.assertEqual(rec["items"]["Apex"], [205, 67.3])
        self.assertNotIn("Apex Event", rec["items"])
        self.assertNotIn("FakeItem", rec["items"])
        self.assertEqual(rec["good"]["Legion Commander"], 47.0)
        self.assertEqual(rec["bad"]["Spirit Breaker"], 30.6)

        # Provenance metadata
        self.assertEqual(rec["source"], dotacounterpick.SOURCE)
        self.assertEqual(rec["parser_version"], dotacounterpick.PARSER_VERSION)
        self.assertEqual(rec["sample_definition"], dotacounterpick.SAMPLE_DEFINITION)
        self.assertEqual(rec["page_date"], "20 December 2026")
        self.assertEqual(rec["patch"], "7.38c")

        meta = dotacounterpick.extract_meta(rec)
        self.assertEqual(
            meta,
            ProviderMeta(
                source="dotacounterpick",
                parser_version="dp-v2",
                sample_definition=dotacounterpick.SAMPLE_DEFINITION,
                page_date="20 December 2026",
                patch="7.38c",
            ),
        )

    def test_parsed_fixtures_integrate_into_validated_snapshot(self) -> None:
        snap = copy.deepcopy(sd.read())
        snap["heroes"]["sniper"]["ms"] = midwaystats.parse_html(MS_SNIPER_HTML)
        snap["heroes"]["sniper"]["dp"] = dotacounterpick.parse_html(DP_SNIPER_HTML)
        validated = validate_snapshot(snap, sd.CAT, strict_dates=True)
        self.assertEqual(validated["heroes"]["sniper"]["ms"]["parser_version"], "ms-v2")
        self.assertEqual(validated["heroes"]["sniper"]["dp"]["parser_version"], "dp-v2")


class NormalizationAndHtmlSanitizationTests(unittest.TestCase):
    def test_midwaystats_literal_backslash_n_normalization(self) -> None:
        raw = r"Chaos Meteor: Contact Damage (Exort):\N & Burn Damage Per Second (Exort):\N & Travel Distance (Wex):\N"
        self.assertEqual(
            midwaystats.normalize_label(raw),
            "Chaos Meteor: Contact Damage (Exort) & Burn Damage Per Second (Exort) & Travel Distance (Wex)",
        )
        dirty_html = MS_SNIPER_HTML.replace(
            "Headshot: Chance",
            r"Headshot: Chance (Exort):\N &amp; Bonus:\N",
        )
        rec = midwaystats.parse_html(dirty_html)
        self.assertIn("Headshot: Chance (Exort) & Bonus", rec["aug"])
        for aug_name in rec["aug"]:
            self.assertNotIn(r"\N", aug_name)

    def test_dotacounterpick_icon_badge_normalization(self) -> None:
        self.assertEqual(dotacounterpick.normalize_souvenir_name("C Curse Whistle"), "Curse Whistle")
        self.assertEqual(dotacounterpick.normalize_souvenir_name("T Training Scope"), "Training Scope")
        # Real phrases like "X Marks the Spot" must NOT be corrupted
        self.assertEqual(dotacounterpick.normalize_souvenir_name("X Marks the Spot"), "X Marks the Spot")

        dirty_html = DP_SNIPER_HTML.replace("<li>Training Scope</li>", "<li>C Curse Whistle</li>")
        rec = dotacounterpick.parse_html(dirty_html)
        self.assertIn("Curse Whistle", rec["start"])
        self.assertNotIn("C Curse Whistle", rec["start"])

    def test_malformed_html_stray_closing_tags_never_make_skip_negative(self) -> None:
        cases = [
            ("</script></script><script>evil</script><p>ok</p>", "ok"),
            ("</style><style>.a{color:red}</style><p>visible</p>", "visible"),
            ("</svg></noscript><svg>secret</svg><noscript>hidden</noscript><p>clean</p>", "clean"),
        ]
        for raw_html, expected in cases:
            parser = Visible()
            parser.feed(raw_html)
            parser.close()
            self.assertGreaterEqual(parser.skip, 0)
            self.assertEqual(parser.result(), expected)
            self.assertEqual(clean(raw_html), expected)


class LayoutChangeRegressionTests(unittest.TestCase):
    def test_midwaystats_layout_changes_raise_value_error(self) -> None:
        mutations = [
            MS_SNIPER_HTML.replace("<h2>Final Items</h2>", "<h2>Popular Items</h2>"),
            MS_SNIPER_HTML.replace("<h2>Augments</h2>", "<h2>Upgrades</h2>"),
            MS_SNIPER_HTML.replace("<h2>Skill Order</h2>", "<h2>Ability Build</h2>"),
            MS_SNIPER_HTML.replace("<h2>Starting Souvenirs</h2>", "<h2>Relics</h2>"),
            MS_SNIPER_HTML.replace("Updated Dec 19, 2026, 4:21 PM UTC. Items", "Last refreshed recently"),
            MS_SNIPER_HTML.replace("7,177 sampled runs", "unknown runs"),
            MS_SNIPER_HTML.replace("30+ minutes it wins 50.3%", "win rate unavailable"),
        ]
        for broken_html in mutations:
            with self.assertRaises(ValueError):
                midwaystats.parse_html(broken_html)

    def test_dotacounterpick_layout_changes_raise_value_error(self) -> None:
        mutations = [
            DP_SNIPER_HTML.replace("<h2>To start with</h2>", "<h2>Opening Souvenirs</h2>"),
            DP_SNIPER_HTML.replace("<h2>Later in the run</h2>", "<h2>Late Souvenirs</h2>"),
            DP_SNIPER_HTML.replace("<h2>All Final Items</h2>", "<h2>Endgame Gear</h2>"),
            DP_SNIPER_HTML.replace("<h2>Wins the most with</h2>", "<h2>Best Allies</h2>"),
            DP_SNIPER_HTML.replace("<h2>Wins the least with</h2>", "<h2>Worst Allies</h2>"),
            DP_SNIPER_HTML.replace("<h2>Best teams with Sniper</h2>", "<h2>Squads</h2>"),
            DP_SNIPER_HTML.replace("Numbers updated on 20 December 2026.", "Updated today"),
            DP_SNIPER_HTML.replace("From 9,067 runs of 30+", "From many games"),
        ]
        for broken_html in mutations:
            with self.assertRaises(ValueError):
                dotacounterpick.parse_html(broken_html)


class DateParsingAndSyncGuardTests(unittest.TestCase):
    def test_locale_independent_date_parsing(self) -> None:
        self.assertEqual(
            parse_provider_date("ms", "Dec 19, 2026, 4:21 PM UTC"),
            datetime(2026, 12, 19, 16, 21, tzinfo=timezone.utc),
        )
        self.assertEqual(
            parse_provider_date("midwaystats", "Jan 1, 2027, 12:05 AM UTC"),
            datetime(2027, 1, 1, 0, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(
            parse_provider_date("midwaystats", "Feb 28, 2026, 12:30 PM UTC"),
            datetime(2026, 2, 28, 12, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(
            parse_provider_date("dp", "20 December 2026"),
            datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            parse_provider_date("dotacounterpick", "5 January 2027"),
            datetime(2027, 1, 5, 0, 0, tzinfo=timezone.utc),
        )

        for src, bad in [
            ("ms", ""),
            ("ms", "new"),
            ("ms", "Foo 19, 2026, 4:21 PM UTC"),
            ("ms", "Feb 30, 2026, 4:21 PM UTC"),
            ("ms", "Dec 19, 2026, 13:00 PM UTC"),
            ("dp", "32 December 2026"),
            ("dp", "20 Dec 2026"),
            ("unknown", "20 December 2026"),
        ]:
            with self.assertRaises(ValueError):
                parse_provider_date(src, bad)

    def test_sync_rejects_date_regression_and_preserves_cache(self) -> None:
        mini_cat = {"sniper": sd.CAT["sniper"]}
        base_seed = {"checked": 0, "heroes": {"sniper": copy.deepcopy(sd.read()["heroes"]["sniper"])}}
        older_ms_html = MS_SNIPER_HTML.replace("Dec 19, 2026, 4:21 PM UTC", "Dec 18, 2026, 4:21 PM UTC")
        older_dp_html = DP_SNIPER_HTML.replace("20 December 2026", "19 December 2026")
        newer_ms_html = MS_SNIPER_HTML.replace("Dec 19, 2026, 4:21 PM UTC", "Dec 21, 2026, 4:21 PM UTC")
        newer_dp_html = DP_SNIPER_HTML.replace("20 December 2026", "21 December 2026")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_path = root / "seed.json"
            cache_path = root / "cache.json"
            backup_path = backup_path_for(cache_path)
            atomic_write_json(seed_path, base_seed)

            def make_fetch(ms_body: str, dp_body: str):
                def _fetch(url: str) -> str:
                    if url.endswith("/robots.txt"):
                        return "User-agent: *\nAllow: /\n"
                    if "midwaystats.com" in url:
                        return ms_body
                    if "dotacounterpick.com" in url:
                        return dp_body
                    raise AssertionError(f"unexpected url: {url}")

                return _fetch

            # 1. Older MS date rejected; cache remains uncreated
            with self.assertRaisesRegex(ValueError, "拒绝回退较旧的数据"):
                sync_catalog(
                    mini_cat,
                    cache_path,
                    seed_path,
                    backup_path=backup_path,
                    force=True,
                    fetch=make_fetch(older_ms_html, newer_dp_html),
                    sleep=lambda _: None,
                    now=lambda: 1000.0,
                )
            self.assertFalse(cache_path.exists())

            # 2. Older DP date rejected; cache remains uncreated
            with self.assertRaisesRegex(ValueError, "拒绝回退较旧的数据"):
                sync_catalog(
                    mini_cat,
                    cache_path,
                    seed_path,
                    backup_path=backup_path,
                    force=True,
                    fetch=make_fetch(newer_ms_html, older_dp_html),
                    sleep=lambda _: None,
                    now=lambda: 1000.0,
                )
            self.assertFalse(cache_path.exists())

            # 3. Newer dates succeed and record top-level provenance meta
            msg = sync_catalog(
                mini_cat,
                cache_path,
                seed_path,
                backup_path=backup_path,
                force=True,
                fetch=make_fetch(newer_ms_html, newer_dp_html),
                sleep=lambda _: None,
                now=lambda: 2000.0,
            )
            self.assertIn("1", msg)
            saved = read_snapshot(cache_path, seed_path, mini_cat, backup_path=backup_path)
            self.assertEqual(saved["checked"], 2000.0)
            self.assertEqual(saved["meta"]["schema_version"], SCHEMA_VERSION)
            self.assertEqual(saved["meta"]["providers"]["ms"]["parser_version"], "ms-v2")
            self.assertEqual(saved["meta"]["providers"]["dp"]["parser_version"], "dp-v2")
            self.assertEqual(saved["meta"]["providers"]["ms"]["page_dates"], ["Dec 21, 2026, 4:21 PM UTC"])
            self.assertEqual(saved["meta"]["providers"]["dp"]["page_dates"], ["21 December 2026"])
            self.assertEqual(saved["meta"]["providers"]["ms"]["patches"], ["7.38c"])

            # 4. Layout break during subsequent sync does NOT corrupt existing valid cache
            broken_ms = newer_ms_html.replace("<h2>Final Items</h2>", "<h2>Broken</h2>")
            with self.assertRaises(ValueError):
                sync_catalog(
                    mini_cat,
                    cache_path,
                    seed_path,
                    backup_path=backup_path,
                    force=True,
                    fetch=make_fetch(broken_ms, newer_dp_html),
                    sleep=lambda _: None,
                    now=lambda: 3000.0,
                )
            still_good = read_snapshot(cache_path, seed_path, mini_cat, backup_path=backup_path)
            self.assertEqual(still_good["checked"], 2000.0)


class FetchSecurityTests(unittest.TestCase):
    def test_fetch_html_blocks_cross_host_and_https_downgrade(self) -> None:
        with patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(b"ok", "https://evil.example/hero/sniper"),
        ):
            with self.assertRaisesRegex(ValueError, "域名跳转"):
                fetch_html("https://midwaystats.com/hero/sniper")

        with patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(b"ok", "http://midwaystats.com/hero/sniper"),
        ):
            with self.assertRaisesRegex(ValueError, "禁止协议降级"):
                fetch_html("https://midwaystats.com/hero/sniper")

        with patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(b"<p>hello</p>", "https://midwaystats.com/hero/sniper"),
        ):
            self.assertEqual(fetch_html("https://midwaystats.com/hero/sniper"), "<p>hello</p>")


class SnapshotRollbackAndCleanupTests(unittest.TestCase):
    def test_malformed_numeric_and_date_fields_roll_back(self) -> None:
        base = copy.deepcopy(sd.read())
        mini_cat = {"sniper": sd.CAT["sniper"]}
        base["heroes"] = {"sniper": base["heroes"]["sniper"]}
        base["checked"] = 321
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache, backup, seed = (root / name for name in ("cache.json", "cache.prev.json", "seed.json"))
            atomic_write_json(backup, base)
            for invalid in ("date", "checked", "sample", "items"):
                broken = copy.deepcopy(base)
                if invalid == "checked":
                    broken["checked"] = None
                else:
                    broken["heroes"]["sniper"]["ms"][invalid] = {
                        "date": "invalid", "sample": float("inf"), "items": [1, 2, 3, 4, 5],
                    }[invalid]
                atomic_write_json(cache, broken)
                self.assertEqual(read_snapshot(cache, seed, mini_cat, backup_path=backup), base)

    def test_direct_publish_guards_date_regression_after_cache_damage(self) -> None:
        mini_cat = {"sniper": sd.CAT["sniper"]}
        base = {"checked": 1, "heroes": {"sniper": copy.deepcopy(sd.read()["heroes"]["sniper"])}}
        newer = copy.deepcopy(base)
        newer["heroes"]["sniper"]["dp"]["date"] = "30 December 2026"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache, backup = root / "cache.json", root / "cache.prev.json"
            atomic_write_json(backup, newer)
            cache.write_text("broken", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "dotacounterpick · sniper · 拒绝回退"):
                publish_snapshot(base, cache, mini_cat, backup_path=backup)
            self.assertEqual(cache.read_text("utf8"), "broken")
            self.assertEqual(read_snapshot(cache, root / "seed.json", mini_cat, backup_path=backup), newer)

    def test_sync_reports_provider_and_hero_for_repeated_fetch_failure(self) -> None:
        mini_cat = {"sniper": sd.CAT["sniper"]}
        calls = []
        def fail(url):
            calls.append(url)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /\n"
            raise TimeoutError("network timeout")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "midwaystats · sniper · network timeout"):
                sync_catalog(mini_cat, root / "cache.json", root / "seed.json", force=True,
                             fetch=fail, sleep=lambda _: None)
            self.assertEqual(len(calls), 3)
            self.assertFalse((root / "cache.json").exists())

    def test_rollback_to_prev_backup_and_seed_fallback(self) -> None:
        base = sd.read()
        v1 = copy.deepcopy(base)
        v1["checked"] = 1001
        v2 = copy.deepcopy(base)
        v2["checked"] = 2002

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache.json"
            backup = backup_path_for(cache)
            seed = ROOT / "seed.json"

            # First publish over non-existent cache -> no backup written yet
            publish_snapshot(v1, cache, sd.CAT, backup_path=backup)
            self.assertTrue(cache.exists())
            self.assertFalse(backup.exists())

            # Corrupting first cache falls back to seed (checked == 0)
            cache.write_text("{corrupt", encoding="utf8")
            self.assertEqual(read_snapshot(cache, seed, sd.CAT, backup_path=backup)["checked"], 0)

            # Re-publish v1 cleanly, then publish v2 -> v1 is preserved in cache.prev.json
            publish_snapshot(v1, cache, sd.CAT, backup_path=backup)
            self.assertFalse(backup.exists())
            publish_snapshot(v2, cache, sd.CAT, backup_path=backup)
            self.assertTrue(backup.exists())
            self.assertEqual(read_snapshot(cache, seed, sd.CAT, backup_path=backup)["checked"], 2002)

            # Invalid publish leaves both cache and backup untouched
            bad = copy.deepcopy(v2)
            bad["heroes"].pop("sniper")
            with self.assertRaises(ValueError):
                publish_snapshot(bad, cache, sd.CAT, backup_path=backup)
            self.assertEqual(read_snapshot(cache, seed, sd.CAT, backup_path=backup)["checked"], 2002)

            # Corrupting cache rolls back to previous valid snapshot v1 (cache.prev.json)
            cache.write_text("not json", encoding="utf8")
            recovered = read_snapshot(cache, seed, sd.CAT, backup_path=backup)
            self.assertEqual(recovered["checked"], 1001)

            # Corrupting both cache and backup falls back to seed.json
            backup.write_text("also broken", encoding="utf8")
            seed_fallback = read_snapshot(cache, seed, sd.CAT, backup_path=backup)
            self.assertEqual(seed_fallback["checked"], 0)

    def test_atomic_write_cleans_temp_file_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "out.json"
            with patch("midway.data.providers.base.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    atomic_write_json(target, {"ok": True})
            self.assertEqual(list(root.iterdir()), [])

            with self.assertRaises(TypeError):
                atomic_write_json(target, {"bad": object()})
            self.assertEqual(list(root.iterdir()), [])

    def test_history_refresh_records_cleans_temp_file_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "events.json").write_text("[]", encoding="utf8")
            fake_history_file = root / "history.py"
            with patch.object(history, "__file__", str(fake_history_file)), patch(
                "os.replace", side_effect=OSError("replace failed")
            ):
                with self.assertRaises(OSError):
                    history.refresh_records(source=lambda mid: {})
            remaining = [p.name for p in root.iterdir()]
            self.assertEqual(remaining, ["events.json"])


class SeedCleanlinessAndCompatTests(unittest.TestCase):
    def test_seed_json_clean_and_valid(self) -> None:
        raw_text = (ROOT / "seed.json").read_text("utf8")
        self.assertNotIn("C Curse Whistle", raw_text)
        self.assertNotIn(r"\\N", raw_text)

        data = sd.validate(sd.read())
        validate_snapshot(data, sd.CAT, strict_dates=True)

        self.assertIn("Curse Whistle", data["heroes"]["bex"]["dp"]["start"])
        self.assertIn("X Marks the Spot", data["heroes"]["kunkka"]["ms"]["skills"])
        for aug_name in data["heroes"]["invoker"]["ms"]["aug"]:
            self.assertNotIn(r"\N", aug_name)

    def test_sync_data_backward_compatible_exports(self) -> None:
        required = (
            "ROOT",
            "CAT",
            "CACHE",
            "UA",
            "Visible",
            "clean",
            "val",
            "block",
            "lines",
            "ms",
            "dp",
            "validate",
            "read",
            "publish",
            "get",
            "sync",
        )
        for name in required:
            self.assertTrue(hasattr(sd, name), f"sync_data missing export: {name}")
        self.assertEqual(sd.UA, "MidwayAdvisor/0.5-dev")


if __name__ == "__main__":
    unittest.main()
