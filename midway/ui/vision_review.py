"""Bounded background OCR and explicit conversion of visible facts to manual input."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict


def _shop_groups(result):
    if result.scene != "shop":
        return []
    groups = {}
    for observation in (*result.observations, *result.pending):
        parts = observation.field.split(".")
        if len(parts) == 3 and parts[0] == "shop_group" and parts[2] in {"entity_id", "price"}:
            field = "total" if parts[2] == "price" else "entity_id"
            groups.setdefault(parts[1], {"slot_id": parts[1], "entity_id": None, "total": None})[field] = observation.value
    return list(groups.values())


class VisionReview:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="midway-ocr")
        self.pipeline = self.future = None
        self.generation = 0
        self.stream = self.last_frame = self.result = self.error = None
        self.future_key = self.result_image = None
        self.hero = None
        self._probe_hero = None
        self._probe_hits = 0
        self.ordinal = 0

    def configure(self, pipeline):
        self.pipeline = pipeline
        self.reset()

    def reset(self):
        self.generation += 1
        self.stream = self.last_frame = self.result = self.error = None
        self.result_image = None
        self.hero = None
        self._probe_hero = None
        self._probe_hits = 0
        self.ordinal = 0

    def disable(self):
        self.configure(None)

    def _work(self, pipeline, generation, ordinal, stream, image):
        if ordinal == 1:
            pipeline.reset()
        result = pipeline.submit(image, str(stream), ordinal)
        probed_hero = None
        if result.scene == "unknown" and callable(getattr(pipeline, "probe_hero", None)):
            probed_hero = pipeline.probe_hero(image)
        return generation, result, tuple(pipeline.last_errors), image, probed_hero

    def feed(self, image, stream, frame):
        if self.pipeline is None:
            return
        if self.stream != stream:
            self.reset()
            self.stream = stream
        self.poll()
        if self.future is not None or frame == self.last_frame:
            return
        self.ordinal += 1
        self.last_frame = frame
        self.error = None
        self.future_key = self.generation, frame
        self.future = self.pool.submit(self._work, self.pipeline, self.generation, self.ordinal, stream, image.copy())

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        key, self.future_key = self.future_key, None
        try:
            generation, result, diagnostics, image, probed_hero = future.result()
        except Exception as error:
            if key[0] == self.generation:
                self.error = str(error)
                self.result = self.result_image = None
            return
        if generation != self.generation or self.pipeline is None:
            return
        previous_scene = self.result[0].scene if self.result else None
        self.result = result, key[1], diagnostics
        self.result_image = image
        if result.scene == "summary" or (result.scene in {"hero", "opening"} and previous_scene not in {"hero", "opening"}):
            self.hero = None
            self._probe_hero = None
            self._probe_hits = 0
        saw_locked = False
        for observation in result.observations:
            if observation.field == "hero_locked":
                self.hero = observation.value
                self._probe_hero = None
                self._probe_hits = 0
                saw_locked = True
        if not saw_locked and probed_hero:
            if probed_hero == self._probe_hero:
                self._probe_hits += 1
                if self._probe_hits >= 2:
                    self.hero = probed_hero
            else:
                self._probe_hero = probed_hero
                self._probe_hits = 1

    def close(self):
        self.disable()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def summary(self):
        if self.pipeline is None:
            return "识别未启用"
        if self.error:
            return "识别失败 · " + self.error
        if not self.result:
            return "识别处理中" if self.future else "等待媒体或捕获画面"
        result, source, _ = self.result
        groups = _shop_groups(result)
        group_note = f" · 商店列证据 {len(groups)} 组" if groups else ""
        return f"场景 {result.scene} · 画面 {source} · 已确认 {len(result.observations)} 项 · 待核对 {len(result.pending)} 项{group_note}"

    def draft(self):
        if self.result is None:
            raise ValueError("尚无已识别的画面")
        result, source, diagnostics = self.result
        if result.scene in {"unknown", "combat", "summary"}:
            raise ValueError("当前场景无法生成建议")
        observations = (*result.observations, *result.pending)
        values = {entry.field: entry.value for entry in observations}
        hero = (values.get("hero_locked") or values.get("hero_hover")) if result.scene == "hero" else (values.get("hero_locked") or self.hero)
        data = dict(hero=hero, room=values.get("room", 0 if result.scene == "hero" else None),
                    difficulty=values.get("difficulty"), gold=values.get("gold"),
                    free_slots=values.get("free_slots"), shop_complete=False, team=list(values.get("team", ())),
                    offers=[], inventory=[])
        if result.scene == "shop":
            data["stage"] = "shop"
        for source_key, target in (("life_price", "life"), ("refresh_cost", "refresh_cost"),
                                   ("lives", "lives"), ("cap", "cap")):
            if source_key in values:
                data[target] = values[source_key]
        offers, inventory = {}, {}
        for name, value in values.items():
            parts = name.split(".")
            if len(parts) == 3 and parts[0] == "offer":
                offers.setdefault(parts[1], {"slot_id": parts[1]})[parts[2]] = value
            elif len(parts) == 4 and parts[0] == "inventory":
                key = (parts[1], parts[2])
                inventory.setdefault(key, {"location": parts[1]})[parts[3]] = value
        for row in offers.values():
            if row.get("entity_id"):
                row.setdefault("price", None)
                data["offers"].append(row)
        data["inventory"] = [row for row in inventory.values() if row.get("entity_id")]
        groups = _shop_groups(result)
        group_summary = []
        if groups:
            group_summary.append("商店列目标与合计，仅供核对。请按实际可购行填写报价。")
            for group in groups:
                name = group["entity_id"] or "目标待核对"
                total = "待核对" if group["total"] is None else f"{group['total']:,} 金"
                group_summary.append(f"{group['slot_id']} · {name} · 合计 {total}")
        evidence = dict(source=source, scene=result.scene, confirmed=[asdict(item) for item in result.observations],
                        pending=[asdict(item) for item in result.pending], diagnostics=diagnostics,
                        shop_groups=groups, shop_group_summary="\n".join(group_summary))
        return data, evidence
