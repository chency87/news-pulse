"""Enrichment service for articles."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from threading import Lock, Thread
from typing import Any, Generator

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from news_pulse.config import get_settings
from news_pulse.db.base import new_id
from news_pulse.db.models import Article, ArticleEntity, EnrichmentDecisionRecord, Entity, Source, Region
from news_pulse.enrichment.decision import EnrichmentDecision, EnrichmentDecisionPolicy
from news_pulse.normalization.text import clean_article_text
from news_pulse.prefilter import NewsPrefilterService, PrefilterResult

logger = logging.getLogger(__name__)


class EnrichmentService:
    """Attach language, region, entity, topic, summary, and embedding metadata."""

    _llm_lock = Lock()
    _MAX_LLM_INPUT_CHARS = 900

    def __init__(self, session_factory: Callable[[], Session] | Session, use_llm: bool = True) -> None:
        if isinstance(session_factory, Session):
            self._fixed_session = session_factory
            self._session_factory_internal = None
        else:
            self._fixed_session = None
            self._session_factory_internal = session_factory
            
        self._llm_service = None
        self._use_llm = use_llm
        self._llm_failed_for_article = False
        self._last_batch_llm_error: str | None = None

    @contextmanager
    def _get_session(self) -> Generator[Session, None, None]:
        """Managed surgical session access."""
        if self._fixed_session:
            yield self._fixed_session
        elif self._session_factory_internal:
            with self._session_factory_internal() as session:
                yield session
        else:
            raise RuntimeError("EnrichmentService initialized without session or factory")

    @property
    def session(self) -> Session:
        """Return the fixed session when this service was built with one."""
        if self._fixed_session:
            return self._fixed_session
        raise RuntimeError("Property .session is only available when initialized with a single session")

    @property
    def llm_service(self):
        """Lazy load LLM service with thread safety."""
        if self._llm_service is None and self._use_llm:
            with self._llm_lock:
                if self._llm_service is not None:
                    return self._llm_service
                try:
                    from news_pulse.ai import get_llm_service
                    self._llm_service = get_llm_service()
                except Exception as e:
                    logger.error(f"Failed to initialize LLM service: {e}")
                    self._llm_service = None
        return self._llm_service

    @classmethod
    def create(cls, session_factory: Callable[[], Session]) -> "EnrichmentService":
        """Factory: create service with settings-driven LLM choice."""
        return cls(session_factory=session_factory)

    def enrich_article(self, article_id: str) -> None:
        """Enrich a normalized article through the same batch path as workers."""

        enriched = self.enrich_batch([article_id])
        if article_id not in enriched:
            raise ValueError(f"Article could not be enriched: {article_id}")

    def _prefilter_article(self, article: Article, session: Session) -> PrefilterResult:
        settings = get_settings()
        if not settings.prefilter_enabled:
            return PrefilterResult(article_id=article.id, field="disabled", fingerprint="", duplicate_of_article_id=None, should_summarize=True, reason="disabled")
        service = NewsPrefilterService(session, duplicate_window_hours=settings.prefilter_duplicate_window_hours, similarity_threshold=settings.prefilter_similarity_threshold)
        return service.prefilter_article(article.id)

    def _decide_enrichment(self, article: Article, prefilter_result: PrefilterResult, session: Session) -> EnrichmentDecision:
        settings = get_settings()
        policy = EnrichmentDecisionPolicy(enabled=settings.llm_policy_enabled, min_content_chars_for_llm=settings.llm_policy_min_content_chars_for_llm, high_value_fields=tuple(settings.llm_policy_high_value_fields), low_value_fields=tuple(settings.llm_policy_low_value_fields), force_llm_fields=tuple(settings.llm_policy_force_llm_fields), skip_llm_fields=tuple(settings.llm_policy_skip_llm_fields))
        decision = policy.decide(article, prefilter_result, needs_full_content=self._needs_full_content(article))
        
        # Update metadata locally before recording
        meta = dict(article.metadata_json or {})
        meta["enrichment_decision"] = decision.to_metadata()
        article.metadata_json = meta

        session.add(EnrichmentDecisionRecord(article_id=article.id, action=decision.action, allow_summary_llm=decision.allow_summary_llm, allow_entity_llm=decision.allow_entity_llm, should_fetch_full_content=decision.should_fetch_full_content, summary_source=decision.summary_source, reason=decision.reason, field=prefilter_result.field, duplicate_of_article_id=prefilter_result.duplicate_of_article_id, metadata_json={"fingerprint": prefilter_result.fingerprint, "prefilter_reason": prefilter_result.reason}))
        session.flush()
        return decision

    def _prepare_enrichment_candidate(self, article_id: str) -> dict[str, Any]:
        """Prepare deterministic enrichment state without holding DB during LLM calls."""

        with self._get_session() as session:
            article = session.get(Article, article_id)
            if article is None:
                raise ValueError(f"Article not found: {article_id}")

            logger.info(f"Enriching article: {article.title[:50]}... ({article.id})")
            prefilter_result = self._prefilter_article(article, session)
            decision = self._decide_enrichment(article, prefilter_result, session)
            title = article.title
            content = article.content
            url = article.url or article.canonical_url
            source_id = article.source_id
            duplicate_id = article.duplicate_of_article_id
            session.commit()

        if decision.should_fetch_full_content:
            fetched = self._fetch_full_content_disconnected(article_id, url)
            if fetched:
                content = fetched
                with self._get_session() as session:
                    article = session.get(Article, article_id)
                    if article is None:
                        raise ValueError(f"Article not found: {article_id}")
                    article.content = fetched
                    prefilter_result = self._prefilter_article(article, session)
                    decision = self._decide_enrichment(article, prefilter_result, session)
                    duplicate_id = article.duplicate_of_article_id
                    session.commit()

        metadata_updates: dict[str, Any] = {
            "region": self._detect_region_from_content(content),
            "topics": self._calculate_topics(title, content),
            "severity": self._calculate_severity(title, content),
        }

        with self._get_session() as session:
            source = session.get(Source, source_id)
            if source and source.region and source.region != "all":
                metadata_updates["region"] = source.region
                metadata_updates["source_region"] = source.region

        summary = None
        summary_source: str | None = None
        entities: list[dict[str, Any]] = []
        if duplicate_id:
            with self._get_session() as session:
                rep = session.get(Article, duplicate_id)
                if rep and rep.summary:
                    summary = rep.summary
                    summary_source = "representative"
                stmt = select(ArticleEntity).where(ArticleEntity.article_id == duplicate_id)
                reps = session.execute(stmt).scalars().all()
                entities = [
                    {"id": r.entity_id, "confidence": r.confidence, "source": "reused"}
                    for r in reps
                ]

        if not entities:
            entities = self._extract_entities_disconnected(article_id, title, content)

        return {
            "article_id": article_id,
            "title": title,
            "content": content,
            "prefilter_result": prefilter_result,
            "decision": decision,
            "metadata_updates": metadata_updates,
            "summary": summary,
            "summary_source": summary_source,
            "entities": entities,
        }

    def _persist_enrichment_candidate(self, candidate: dict[str, Any]) -> None:
        """Persist one prepared enrichment result."""

        article_id = candidate["article_id"]
        content = candidate["content"]
        prefilter_result = candidate["prefilter_result"]
        decision = candidate["decision"]
        metadata_updates = candidate["metadata_updates"]
        summary = candidate["summary"]
        summary_source = candidate.get("summary_source")
        llm_error = candidate.get("llm_error")
        entities = candidate["entities"]

        with self._get_session() as session:
            article = session.get(Article, article_id)
            if article is None:
                raise ValueError(f"Article not found: {article_id}")

            if prefilter_result.duplicate_of_article_id:
                article.duplicate_of_article_id = prefilter_result.duplicate_of_article_id

            if "region" in metadata_updates:
                article.region = metadata_updates["region"]
            if "source_region" in metadata_updates:
                article.source_region = metadata_updates["source_region"]
            if not article.region:
                article.region = Region.ALL.value

            meta = dict(article.metadata_json or {})
            meta["enrichment_decision"] = decision.to_metadata()
            if "topics" in metadata_updates:
                existing = meta.get("topics", [])
                meta["topics"] = sorted(set(existing) | set(metadata_updates["topics"]))
            if "severity" in metadata_updates:
                meta["estimated_severity"] = metadata_updates["severity"]

            if summary:
                article.summary = summary
                actual_summary_source = summary_source or "generated"
            elif article.summary:
                actual_summary_source = "existing"
            elif not article.summary:
                article.summary = self._fallback_summary(content)
                actual_summary_source = "fallback"

            meta["enrichment_status"] = {
                "summary_source": actual_summary_source,
                "llm_summary_used": actual_summary_source == "llm",
                "llm_summary_allowed": decision.allow_summary_llm,
                "llm_entity_used": False,
                "duplicate_of_article_id": prefilter_result.duplicate_of_article_id,
            }
            if llm_error:
                meta["enrichment_status"]["llm_error"] = llm_error
            article.metadata_json = meta

            for ent in entities:
                if ent.get("source") == "reused":
                    self._link_article_entity_session(
                        session,
                        article.id,
                        ent["id"],
                        ent["confidence"],
                        {"source": "reused"},
                    )
                else:
                    rec = self._get_or_create_entity_session(session, ent["type"], ent["name"])
                    self._link_article_entity_session(
                        session,
                        article.id,
                        rec.id,
                        ent["confidence"],
                        ent["evidence"],
                    )
            session.commit()

    def _needs_full_content(self, article: Article) -> bool:
        content = (article.content or "").strip()
        return not content or content.startswith(("http://", "https://"))

    def _fetch_full_content_disconnected(self, article_id: str, url: str | None) -> str | None:
        if not url:
            return None

        from urllib.parse import urlparse

        hostname = (urlparse(url).hostname or "").casefold()
        if hostname.endswith((".test", ".example", ".invalid", ".localhost")):
            return None

        async def _fetch() -> str | None:
            import httpx
            from bs4 import BeautifulSoup
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    soup = BeautifulSoup(resp.text, "html.parser")
                    for script in soup(["script", "style"]): script.decompose()
                    paragraphs = soup.find_all("p")
                    text = " ".join(p.get_text() for p in paragraphs)
                    import re
                    cleaned = clean_article_text(re.sub(r"\s+", " ", text))
                    return cleaned if len(cleaned) > 100 else None
                except Exception: return None
        return _run_awaitable_sync(_fetch)

    def _create_summary_disconnected(self, article_id: str, content: str) -> str | None:
        if not content or not self.llm_service or not self.llm_service.is_available(): return None
        try:
            async def _summarize() -> str: return await self.llm_service.summarize(self._llm_input_excerpt(content))
            return _run_awaitable_sync(_summarize)
        except Exception:
            self._llm_failed_for_article = True
            return None

    def _create_summaries_batch_disconnected(
        self,
        candidates: list[dict[str, Any]],
    ) -> dict[str, str]:
        """Create summaries for multiple candidates with one LLM request when possible."""

        if not candidates or not self.llm_service or not self.llm_service.is_available():
            return {}

        self._last_batch_llm_error = None
        items = [
            {
                "id": candidate["article_id"],
                "title": candidate["title"],
                "content": self._llm_input_excerpt(candidate["content"]),
            }
            for candidate in candidates
            if candidate.get("content")
        ]
        if not items:
            return {}

        try:
            if hasattr(self.llm_service, "summarize_batch"):
                summaries: dict[str, str] = {}
                for chunk in self._chunk_llm_items(items):
                    async def _summarize_batch(batch: list[dict[str, str]] = chunk) -> dict[str, str]:
                        return await self.llm_service.summarize_batch(batch)

                    summaries.update(_run_awaitable_sync(_summarize_batch))
                return summaries

            # Compatibility for tests or custom providers that only implement summarize.
            summaries: dict[str, str] = {}
            for item in items:
                async def _summarize_one(content: str = item["content"]) -> str:
                    return await self.llm_service.summarize(content)

                summaries[item["id"]] = _run_awaitable_sync(_summarize_one)
            return summaries
        except Exception as exc:
            self._last_batch_llm_error = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "Batch LLM summarization failed: %s: %s",
                type(exc).__name__,
                exc,
                exc_info=True,
            )
            return {}

    def _extract_entities_disconnected(self, article_id: str, title: str, content: str) -> list[dict[str, Any]]:
        extracted = []
        combined_content = f"{title} {content}"
        keyword_entities = self._find_entities_val(combined_content)
        for name, kind in keyword_entities:
            extracted.append({"name": name, "type": kind, "confidence": 0.8, "evidence": {"source": "keyword_matching"}})
        return extracted

    def _calculate_topics(self, title: str, content: str) -> list[str]:
        content_lower = (title + " " + content).lower()
        topics = []
        topic_keywords = {"conflict": ["war", "military", "attack", "bomb", "missile", "troops", "fighting", "conflict", "battle"], "politics": ["election", "government", "parliament", "president", "minister", "vote", "politics", "law", "policy"], "economy": ["economy", "stock", "market", "trade", "inflation", "gdp", "business", "finance"], "health": ["virus", "pandemic", "disease", "health", "vaccine", "outbreak", "hospital"], "climate": ["climate", "warming", "emissions", "carbon", "flood", "drought", "environment"], "technology": ["ai", "technology", "tech", "cyber", "software", "digital", "crypto", "semiconductor"], "security": ["security", "terror", "threat", "intelligence", "espionage", "cybersecurity"]}
        for topic, keywords in topic_keywords.items():
            if any(kw in content_lower for kw in keywords): topics.append(topic)
        return topics

    def _calculate_severity(self, title: str, content: str) -> str | None:
        content_lower = (title + " " + content).lower()
        severity_keywords = {"critical": ["death", "killed", "mass", "casualties", "breaking", "emergency"], "high": ["attack", "crisis", "military", "conflict", "war", "injured", "bomb"], "medium": ["protest", "dispute", "tension", "unrest", "warning"], "low": ["meeting", "visit", "announcement", "statement"]}
        for level in ["critical", "high", "medium", "low"]:
            if any(kw in content_lower for kw in severity_keywords[level]): return level
        return None

    def _fallback_summary(self, content: str) -> str:
        if len(content) <= 200: return content
        sentences = content.split(".")
        return sentences[0].strip() + "." if len(sentences) >= 2 else content[:200].strip() + "..."

    def _detect_region_from_content(self, content: str) -> str | None:
        if not content: return Region.ALL.value
        content_lower = content.lower()
        region_keywords = {"us": ["united states", "usa", "washington", "california", "new york", "pentagon", "white house"], "latam": ["latin america", "brasil", "brazil", "mexico", "argentina", "chile", "colombia", "venezuela"], "middle-east": ["middle east", "israel", "gaza", "iran", "saudi", "lebanon", "syria", "iraq", "yemen"], "europe-russia": ["europe", "russia", "ukraine", "france", "germany", "nato", "uk ", "united kingdom", "brussels"], "asia": ["china", "japan", "korea", "india", "taiwan", "indonesia", "beijing", "tokyo", "seoul"], "africa": ["africa", "nigeria", "south africa", "kenya", "egypt", "sudan", "ethiopia"]}
        for region, keywords in region_keywords.items():
            if any(kw in content_lower for kw in keywords): return region
        return Region.ALL.value

    def _find_entities_val(self, content: str) -> list[tuple[str, str]]:
        if not content: return []
        entities = []
        found_entities = set()
        content_lower = content.lower()
        country_entities = {"united states": "country", "usa": "country", "russia": "country", "china": "country", "ukraine": "country", "iran": "country", "israel": "country", "japan": "country", "india": "country", "brazil": "country", "france": "country", "germany": "country", "north korea": "country", "south korea": "country", "taiwan": "country", "united kingdom": "country", "canada": "country", "australia": "country"}
        for name, kind in country_entities.items():
            if name in content_lower and name not in found_entities:
                entities.append((name.title(), kind))
                found_entities.add(name)
        return entities[:20]

    def _get_or_create_entity_session(self, session: Session, kind: str, canonical_name: str) -> Entity:
        stmt = select(Entity).where(Entity.kind == kind, Entity.canonical_name == canonical_name)
        existing = session.execute(stmt).scalar_one_or_none()
        if existing: return existing
        entity = Entity(id=new_id(), kind=kind, canonical_name=canonical_name, aliases=[], metadata_json={})
        try:
            with session.begin_nested():
                session.add(entity)
                session.flush()
            return entity
        except IntegrityError:
            return session.execute(stmt).scalar_one()

    def _link_article_entity_session(self, session: Session, article_id: str, entity_id: str, confidence: float, evidence: dict[str, object]) -> None:
        existing = session.execute(select(ArticleEntity).where(ArticleEntity.article_id == article_id, ArticleEntity.entity_id == entity_id)).scalar_one_or_none()
        if existing: return
        link = ArticleEntity(id=new_id(), article_id=article_id, entity_id=entity_id, confidence=confidence, evidence=evidence)
        try:
            with session.begin_nested():
                session.add(link)
                session.flush()
        except IntegrityError: pass

    # COMPATIBILITY METHODS FOR TESTS
    def _get_or_create_entity(self, kind: str, canonical_name: str) -> Entity:
        with self._get_session() as session:
            return self._get_or_create_entity_session(session, kind, canonical_name)

    def _link_article_entity(self, article_id: str, entity_id: str, confidence: float, evidence: dict[str, object]) -> None:
        with self._get_session() as session:
            self._link_article_entity_session(session, article_id, entity_id, confidence, evidence)

    def _create_summary(self, article: Article, allow_llm: bool = True) -> None:
        summary = self._create_summary_disconnected(article.id, article.content)
        if summary: article.summary = summary
        else: article.summary = self._fallback_summary(article.content)

    def _extract_entities(self, article: Article, allow_llm: bool = True) -> None:
        ents = self._extract_entities_disconnected(article.id, article.title, article.content)
        with self._get_session() as session:
            for ent in ents:
                rec = self._get_or_create_entity_session(session, ent["type"], ent["name"])
                self._link_article_entity_session(session, article.id, rec.id, ent["confidence"], ent["evidence"])
            session.commit()

    def _classify_region(self, article: Article) -> None:
        article.region = self._detect_region_from_content(article.content)

    def _classify_topics(self, article: Article) -> None:
        topics = self._calculate_topics(article.title, article.content)
        if topics:
            meta = dict(article.metadata_json or {})
            meta["topics"] = sorted(set(meta.get("topics", [])) | set(topics))
            article.metadata_json = meta

    def _estimate_severity(self, article: Article) -> None:
        sev = self._calculate_severity(article.title, article.content)
        if sev:
            meta = dict(article.metadata_json or {})
            meta["estimated_severity"] = sev
            article.metadata_json = meta

    def _llm_input_excerpt(self, content: str) -> str:
        limit = max(1, get_settings().llm_article_excerpt_chars)
        return content[:limit]

    def _chunk_llm_items(self, items: list[dict[str, str]]) -> list[list[dict[str, str]]]:
        settings = get_settings()
        max_items = max(1, settings.llm_batch_max_items)
        max_chars = max(1, settings.llm_batch_max_prompt_chars)
        chunks: list[list[dict[str, str]]] = []
        current: list[dict[str, str]] = []
        current_chars = 0

        for item in items:
            item_chars = len(item.get("id", "")) + len(item.get("title", "")) + len(item.get("content", ""))
            if current and (len(current) >= max_items or current_chars + item_chars > max_chars):
                chunks.append(current)
                current = []
                current_chars = 0
            current.append(item)
            current_chars += item_chars

        if current:
            chunks.append(current)
        return chunks

    def enrich_batch(self, article_ids: list[str]) -> list[str]:
        """Enrich a batch with one LLM summary request for eligible articles."""

        candidates: list[dict[str, Any]] = []
        enriched: list[str] = []
        for article_id in article_ids:
            try:
                candidates.append(self._prepare_enrichment_candidate(article_id))
            except Exception as exc:
                logger.warning(
                    "Skipping article during enrichment preparation",
                    extra={"article_id": article_id, "error_type": type(exc).__name__},
                )

        llm_candidates = [
            candidate
            for candidate in candidates
            if not candidate["summary"] and candidate["decision"].allow_summary_llm
        ]
        summaries = self._create_summaries_batch_disconnected(llm_candidates)
        for candidate in llm_candidates:
            summary = summaries.get(candidate["article_id"])
            if summary:
                candidate["summary"] = summary
                candidate["summary_source"] = "llm"
            elif self._last_batch_llm_error:
                candidate["llm_error"] = self._last_batch_llm_error

        for candidate in candidates:
            try:
                self._persist_enrichment_candidate(candidate)
                enriched.append(candidate["article_id"])
                logger.info(f"Enrichment complete for article: {candidate['article_id']}")
            except Exception as exc:
                logger.warning(
                    "Skipping article during enrichment persistence",
                    extra={
                        "article_id": candidate["article_id"],
                        "error_type": type(exc).__name__,
                    },
                )
        return enriched


def _run_awaitable_sync[T](factory: Callable[[], Awaitable[T]]) -> T:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())
    result: T | None = None
    error: BaseException | None = None
    def _runner() -> None:
        nonlocal result, error
        try: result = asyncio.run(factory())
        except BaseException as exc: error = exc
    thread = Thread(target=_runner)
    thread.start()
    thread.join()
    if error: raise error
    return result  # type: ignore
