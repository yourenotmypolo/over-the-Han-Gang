"""그래프 저장소.

- Neo4jStore : 실제 그래프 DB (NEO4J_URI 가 설정되어 있으면 사용)
- MemoryStore: 같은 인터페이스의 파일 기반 저장소 (Neo4j 연결이 안 될 때 자동 대체, 테스트용)

그래프 모델
  (:Entity {id, name, type, aliases, description, first_episode, embedding})
  (:Scene  {id, episode, scene_no, story_time, is_flashback, time_key, location, characters, title, text})
  (:Entity)-[:APPEARS_IN]->(:Scene),  (:Scene)-[:AT]->(:Entity 장소)
  (:Entity)-[:FACT {id, predicate, category, episode, scene_id, valid_from, valid_to, ...}]->(:Entity | :Value)
"""
from __future__ import annotations

import json
import logging
from dataclasses import fields
from pathlib import Path
from typing import Iterable, Optional

from . import config
from .models import Entity, Fact, Scene

log = logging.getLogger(__name__)


def _from_dict(cls, d: dict):
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in names})


class GraphStore:
    kind = "base"

    # --- 엔티티 ---
    def entities(self) -> list[Entity]: raise NotImplementedError
    def upsert_entity(self, e: Entity) -> None: raise NotImplementedError

    def get_entity(self, eid: str) -> Optional[Entity]:
        return next((e for e in self.entities() if e.id == eid), None)

    # --- 장면 ---
    def scenes(self) -> list[Scene]: raise NotImplementedError
    def add_scene(self, s: Scene) -> None: raise NotImplementedError

    # --- 사실 ---
    def facts(self) -> list[Fact]: raise NotImplementedError
    def add_fact(self, f: Fact) -> None: raise NotImplementedError
    def update_fact(self, f: Fact) -> None: raise NotImplementedError
    def subgraph(self, entity_ids: Iterable[str], hops: int = 1) -> list[Fact]: raise NotImplementedError

    def reset(self) -> None: raise NotImplementedError
    def save(self) -> None: pass

    # --- 메타 (의도됨 목록 등): 두 저장소 모두 파일로 보관 ---
    def _load_meta(self) -> dict:
        p = config.STATE_FILE
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"intended": []}

    def _save_meta(self, meta: dict) -> None:
        config.DATA_DIR.mkdir(exist_ok=True)
        config.STATE_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    def intended_signatures(self) -> set[str]:
        return set(self._load_meta().get("intended", []))

    def add_intended(self, signature: str) -> None:
        meta = self._load_meta()
        s = set(meta.get("intended", []))
        s.add(signature)
        meta["intended"] = sorted(s)
        self._save_meta(meta)

    def clear_meta(self) -> None:
        self._save_meta({"intended": []})


# ---------------------------------------------------------------------------
class MemoryStore(GraphStore):
    kind = "memory"

    def __init__(self, path: Optional[Path] = None, persist: bool = True):
        self.path = path or (config.DATA_DIR / "graph_memory.json")
        self.persist = persist
        self._entities: dict[str, Entity] = {}
        self._scenes: dict[str, Scene] = {}
        self._facts: dict[str, Fact] = {}
        if persist and self.path.exists():
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self._entities = {x["id"]: _from_dict(Entity, x) for x in d.get("entities", [])}
            self._scenes = {x["id"]: _from_dict(Scene, x) for x in d.get("scenes", [])}
            self._facts = {x["id"]: _from_dict(Fact, x) for x in d.get("facts", [])}

    def entities(self): return list(self._entities.values())
    def get_entity(self, eid): return self._entities.get(eid)
    def upsert_entity(self, e): self._entities[e.id] = e
    def scenes(self): return sorted(self._scenes.values(), key=lambda s: (s.episode, s.scene_no))
    def add_scene(self, s): self._scenes[s.id] = s
    def facts(self): return list(self._facts.values())
    def add_fact(self, f): self._facts[f.id] = f
    def update_fact(self, f): self._facts[f.id] = f

    def subgraph(self, entity_ids, hops=1):
        ids = set(entity_ids)
        frontier = set(ids)
        picked: dict[str, Fact] = {}
        for _ in range(max(1, hops)):
            nxt = set()
            for f in self._facts.values():
                ends = {f.subject} | ({f.object} if f.object_is_entity else set())
                if ends & frontier:
                    picked[f.id] = f
                    nxt |= ends
            frontier = nxt - ids
            ids |= nxt
        for f in self._facts.values():
            if f.category == "world_rule":
                picked[f.id] = f
        return list(picked.values())

    def reset(self):
        self._entities, self._scenes, self._facts = {}, {}, {}
        self.save()

    def save(self):
        if not self.persist:
            return
        config.DATA_DIR.mkdir(exist_ok=True)
        d = {
            "entities": [e.to_dict(with_embedding=True) for e in self._entities.values()],
            "scenes": [s.to_dict() for s in self._scenes.values()],
            "facts": [f.to_dict() for f in self._facts.values()],
        }
        for s in d["scenes"]:
            s.pop("label", None)
        self.path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
class Neo4jStore(GraphStore):
    kind = "neo4j"

    def __init__(self):
        import re

        import certifi
        import neo4j
        from neo4j import GraphDatabase
        from neo4j.exceptions import AuthError

        uri, kw = config.NEO4J_URI, {}
        if uri.startswith(("neo4j+s://", "bolt+s://")):
            # Windows 시스템 인증서 저장소에 Aura 의 루트 인증서가 없는 경우가 있어 certifi 묶음을 쓴다
            uri = uri.replace("+s://", "://", 1)
            kw = {"encrypted": True, "trusted_certificates": neo4j.TrustCustomCAs(certifi.where())}
        # 최근 Aura 는 사용자 이름·DB 이름이 'neo4j' 가 아니라 인스턴스 ID 다. 인증 실패 시 그것으로 한 번 더 시도.
        iid = re.sub(r"^[a-z0-9+]+://", "", uri).split(".")[0]
        candidates = [(config.NEO4J_USER, config.NEO4J_DATABASE)]
        if ".databases.neo4j.io" in uri and (iid, iid) not in candidates:
            candidates.append((iid, iid))
        last: Exception | None = None
        for user, db in candidates:
            try:
                self.driver = GraphDatabase.driver(uri, auth=(user, config.NEO4J_PASSWORD), **kw)
                self.driver.verify_connectivity()
                self.db = db
                self._q("RETURN 1")
                last = None
                break
            except Exception as e:
                last = e
                if not isinstance(e, AuthError) and "DatabaseNotFound" not in str(e):
                    raise
        if last:
            raise last
        self._q("CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE")
        self._q("CREATE CONSTRAINT scene_id IF NOT EXISTS FOR (s:Scene) REQUIRE s.id IS UNIQUE")

    def _q(self, query: str, **params):
        records, _, _ = self.driver.execute_query(query, params, database_=self.db)
        return records

    # 엔티티
    def entities(self):
        return [_from_dict(Entity, dict(r["p"])) for r in self._q("MATCH (e:Entity) RETURN properties(e) AS p")]

    def get_entity(self, eid):
        rs = self._q("MATCH (e:Entity {id:$id}) RETURN properties(e) AS p", id=eid)
        return _from_dict(Entity, dict(rs[0]["p"])) if rs else None

    def upsert_entity(self, e):
        props = e.to_dict(with_embedding=True)
        self._q("MERGE (e:Entity {id:$id}) SET e += $props", id=e.id, props=props)

    # 장면
    def scenes(self):
        rs = self._q("MATCH (s:Scene) RETURN properties(s) AS p ORDER BY s.episode, s.scene_no")
        out = []
        for r in rs:
            d = dict(r["p"])
            d.setdefault("characters", [])
            d.setdefault("time_key", None)
            d.setdefault("location", None)
            out.append(_from_dict(Scene, d))
        return out

    def add_scene(self, s):
        props = s.to_dict()
        props.pop("label", None)
        self._q(
            """
            MERGE (s:Scene {id:$id}) SET s += $props
            WITH s
            UNWIND $chars AS cid
            MATCH (e:Entity {id:cid})
            MERGE (e)-[:APPEARS_IN]->(s)
            """,
            id=s.id, props=props, chars=s.characters,
        )
        if s.location:
            self._q("MATCH (s:Scene {id:$sid}), (l:Entity {id:$lid}) MERGE (s)-[:AT]->(l)", sid=s.id, lid=s.location)

    # 사실
    @staticmethod
    def _fact(p) -> Fact:
        d = dict(p)
        d.setdefault("valid_to", None)
        d.setdefault("closed_at_episode", None)
        d.setdefault("last_episode", None)  # Neo4j 는 null 속성을 저장하지 않는다
        return _from_dict(Fact, d)

    def facts(self):
        return [self._fact(r["p"]) for r in self._q("MATCH ()-[r:FACT]->() RETURN properties(r) AS p")]

    def add_fact(self, f):
        props = f.to_dict()
        if f.object_is_entity:
            self._q(
                "MATCH (a:Entity {id:$s}), (b:Entity {id:$o}) CREATE (a)-[r:FACT]->(b) SET r += $props",
                s=f.subject, o=f.object, props=props,
            )
        else:
            self._q(
                "MATCH (a:Entity {id:$s}) MERGE (v:Value {text:$o}) CREATE (a)-[r:FACT]->(v) SET r += $props",
                s=f.subject, o=f.object, props=props,
            )

    def update_fact(self, f):
        self._q("MATCH ()-[r:FACT {id:$id}]->() SET r += $props", id=f.id, props=f.to_dict())

    def subgraph(self, entity_ids, hops=1):
        ids = list(entity_ids)
        q = """
        MATCH (e:Entity)-[r:FACT]-() WHERE e.id IN $ids RETURN properties(r) AS p
        UNION
        MATCH ()-[r:FACT {category:'world_rule'}]->() RETURN properties(r) AS p
        """
        if hops >= 2:
            q += """
            UNION
            MATCH (e:Entity)-[:FACT]-(n:Entity)-[r:FACT]-() WHERE e.id IN $ids RETURN properties(r) AS p
            """
        return [self._fact(r["p"]) for r in self._q(q, ids=ids)]

    def reset(self):
        self._q("MATCH (n) WHERE n:Entity OR n:Scene OR n:Value DETACH DELETE n")


# ---------------------------------------------------------------------------
_store: GraphStore | None = None
store_warning: str = ""


def get_store() -> GraphStore:
    global _store, store_warning
    if _store is not None:
        return _store
    if config.NEO4J_URI:
        try:
            _store = Neo4jStore()
            log.info("Neo4j 연결됨: %s", config.NEO4J_URI)
            return _store
        except Exception as e:  # 연결 실패 시 시연이 막히지 않도록 메모리 저장소로 대체
            store_warning = f"Neo4j 연결 실패로 메모리 저장소를 사용합니다: {e}"
            log.warning(store_warning)
    else:
        store_warning = "NEO4J_URI 가 없어 메모리 저장소를 사용합니다."
    _store = MemoryStore()
    return _store
