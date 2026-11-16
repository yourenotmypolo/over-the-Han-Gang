"""검사용 임시 레이어.

새 원고를 검사할 때는 기존 그래프를 건드리지 않고 이 레이어에 새 엔티티·장면·사실을 쌓는다.
작가가 '반영'을 누르면 commit() 으로 실제 저장소에 기록한다.
"""
from __future__ import annotations

import copy

from .models import Entity, Fact, Scene
from .store import GraphStore


class OverlayStore(GraphStore):
    kind = "overlay"

    def __init__(self, base: GraphStore):
        self.base = base
        self.new_entities: dict[str, Entity] = {}
        self.new_scenes: dict[str, Scene] = {}
        self.new_facts: dict[str, Fact] = {}
        self.updated_facts: dict[str, Fact] = {}
        # 기존 객체를 직접 바꾸지 않도록 복사본으로 작업한다
        self._base_entities = {e.id: copy.deepcopy(e) for e in base.entities()}
        self._base_facts = {f.id: copy.deepcopy(f) for f in base.facts()}
        self._base_scenes = base.scenes()

    def intended_signatures(self):
        return self.base.intended_signatures()

    def add_intended(self, signature):
        self.base.add_intended(signature)

    def entities(self):
        d = dict(self._base_entities)
        d.update(self.new_entities)
        return list(d.values())

    def get_entity(self, eid):
        return self.new_entities.get(eid) or self._base_entities.get(eid)

    def upsert_entity(self, e: Entity):
        self.new_entities[e.id] = e

    def scenes(self):
        return sorted([*self._base_scenes, *self.new_scenes.values()], key=lambda s: (s.episode, s.scene_no))

    def add_scene(self, s: Scene):
        self.new_scenes[s.id] = s

    def facts(self):
        d = dict(self._base_facts)
        d.update(self.updated_facts)
        d.update(self.new_facts)
        return list(d.values())

    def add_fact(self, f: Fact):
        self.new_facts[f.id] = f

    def update_fact(self, f: Fact):
        if f.id in self.new_facts:
            self.new_facts[f.id] = f
        else:
            self.updated_facts[f.id] = f

    def subgraph(self, entity_ids, hops=1):
        ids = set(entity_ids)
        base_ids = ids & set(self._base_entities)
        picked = {f.id: f for f in self.base.subgraph(base_ids, hops)} if base_ids else {}
        picked = {k: self._base_facts.get(k, v) for k, v in picked.items()}
        picked.update({k: v for k, v in self.updated_facts.items() if k in picked})
        for f in self.new_facts.values():
            if f.subject in ids or (f.object_is_entity and f.object in ids) or f.category == "world_rule":
                picked[f.id] = f
        if not base_ids:
            for f in self._base_facts.values():
                if f.category == "world_rule":
                    picked.setdefault(f.id, f)
        return list(picked.values())

    def commit(self) -> None:
        for e in self.new_entities.values():
            self.base.upsert_entity(e)
        for s in self.new_scenes.values():
            self.base.add_scene(s)
        for f in self.new_facts.values():
            self.base.add_fact(f)
        for f in self.updated_facts.values():
            self.base.update_fact(f)
        self.base.save()
