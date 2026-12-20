from sqlalchemy import text

from app.knowledge import verify_excerpt
from app.model_adapters import ModelAdapter, ProviderUnavailable, check_provider
from app.recovery import RecoveryStore, require_ready
from app.search import corpus_release, safe_evidence, search


def check_mode(settings):
    if settings.simulated_test_provider and (
        settings.provider_mode != "fixture" or settings.retrieval_profile.endswith("-approved")
    ):
        raise ProviderUnavailable("simulated test provider is permitted only in local fixture profiles")
    permitted = {
        "g0": {"fixture"},
        "g1-local": {"fixture"},
        "g1-approved": {"deterministic-only", "live"},
        "g2-local": {"fixture"},
        "g3-local": {"fixture"},
        "g4-local": {"fixture", "live"},
        "g4-approved": {"deterministic-only", "live"},
    }
    if settings.provider_mode not in permitted[settings.retrieval_profile]:
        raise ProviderUnavailable("provider mode is incompatible with the selected corpus")
    if settings.provider_mode == "live":
        check_provider(settings)


def ready_release(connection, settings):
    if settings.retrieval_profile.endswith("-approved"):
        with RecoveryStore(settings.recovery_store).guard() as record:
            require_ready(connection, record, offline=settings.offline_data_dir is not None)
    release = corpus_release(connection, settings.retrieval_profile.split("-", 1)[1])
    if settings.offline_inference_release and (
        release != settings.offline_inference_release or connection.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM release_members m WHERE m.release_id=:r AND NOT EXISTS (
                    SELECT 1 FROM serving_release_members safe WHERE safe.release_id=m.release_id
                    AND safe.source_version_id=m.source_version_id
                )
            )
        """), {"r": release}).scalar_one()
    ):
        return None
    if (
        release
        and settings.retrieval_profile in {"g2-local", "g3-local"}
        and not connection.execute(
            text("""SELECT EXISTS (SELECT 1 FROM knowledge_items WHERE release_id=:release
               AND validation='valid' AND approval='approved')"""),
            {"release": release},
        ).scalar_one()
    ):
        return None
    if (
        release
        and settings.retrieval_profile.startswith("g4-")
        and not connection.execute(
            text("SELECT EXISTS (SELECT 1 FROM serving_release_members WHERE release_id=:release)"),
            {"release": release},
        ).scalar_one()
    ):
        return None
    if release and settings.provider_mode == "live":
        missing = connection.execute(
            text("""
            SELECT EXISTS (
                SELECT 1 FROM serving_release_members rm JOIN chunks c ON c.source_version_id = rm.source_version_id
                JOIN source_versions v ON v.id=c.source_version_id
                WHERE rm.release_id = :release AND (v.effective_date IS NULL OR v.effective_date <= CURRENT_DATE)
                AND NOT EXISTS (
                    SELECT 1 FROM chunk_embeddings ce WHERE ce.chunk_id = c.id AND ce.model = :model
                    AND ce.dimensions = :dimensions AND NOT ce.test_only
                )
            )
        """),
            {
                "release": release,
                "model": f"{settings.provider}:{settings.embedding_model}",
                "dimensions": settings.embedding_dimensions,
            },
        ).scalar_one()
        if missing:
            raise ProviderUnavailable("approved release embeddings are not ready")
    return release


def answer_g1(engine, settings, question, language):
    provider = None
    try:
        with engine.connect() as connection:
            release = ready_release(connection, settings)
        if not release or language not in {"auto", "en"}:
            return release, []
        semantic = None
        if settings.provider_mode == "live":
            provider = ModelAdapter(settings)
            semantic = (provider, provider.embed([question])[0])
        with engine.connect() as connection:
            candidates = search(
                connection,
                release,
                question,
                limit=settings.retrieval_k,
                constant=settings.rrf_constant,
                semantic=semantic,
            )
        citations = safe_evidence(candidates, question)
        if provider and citations:
            selected = provider.select_evidence(
                question, [{"id": citation.id, "excerpt": citation.excerpt} for citation in citations]
            )
            by_id = {citation.id: citation for citation in citations}
            citations = [by_id[evidence_id] for evidence_id in selected]
        if provider and citations:
            available = frozenset(int(citation.id) for citation in citations)
            with engine.connect() as connection:
                if ready_release(connection, settings) != release:
                    return release, []
                citations = [
                    verified
                    for citation in citations
                    if (verified := verify_excerpt(connection, release, citation, available)) is not None
                ]
        return release, citations
    finally:
        if provider:
            provider.log_usage(engine=engine)
