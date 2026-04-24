"""Article routes."""

from fastapi import APIRouter

from news_pulse.api.schemas import ArticleResponse
from news_pulse.db.models import Article
from news_pulse.db.session import get_session
from news_pulse.normalization.text import clean_article_text

router = APIRouter(prefix="/articles", tags=["articles"])


def _article_response(article: Article) -> ArticleResponse:
    metadata = article.metadata_json if isinstance(article.metadata_json, dict) else {}
    enrichment_decision = metadata.get("enrichment_decision")
    enrichment_status = metadata.get("enrichment_status")
    prefilter = metadata.get("prefilter")
    return ArticleResponse(
        id=article.id,
        title=article.title,
        summary=clean_article_text(article.summary) if article.summary else None,
        content=clean_article_text(article.content) if article.content else None,
        url=article.url,
        source_id=article.source_id,
        region=article.region,
        cluster_id=article.cluster_id,
        duplicate_of_article_id=article.duplicate_of_article_id,
        enrichment_decision=(
            enrichment_decision if isinstance(enrichment_decision, dict) else None
        ),
        enrichment_status=(
            enrichment_status if isinstance(enrichment_status, dict) else None
        ),
        prefilter=prefilter if isinstance(prefilter, dict) else None,
        created_at=article.created_at,
    )


@router.get("", response_model=list[ArticleResponse])
def list_articles(
    source_id: str | None = None,
    cluster_id: str | None = None,
    region: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    with get_session() as session:
        from sqlalchemy import select

        stmt = select(Article).order_by(Article.created_at.desc())
        if source_id:
            stmt = stmt.where(Article.source_id == source_id)
        if cluster_id:
            stmt = stmt.where(Article.cluster_id == cluster_id)
        if region:
            stmt = stmt.where(Article.region == region)

        articles = session.execute(stmt.limit(limit).offset(offset)).scalars().all()
        return [_article_response(article) for article in articles]


@router.get("/{article_id}", response_model=ArticleResponse)
def get_article(article_id: str):
    with get_session() as session:
        from fastapi import HTTPException

        article = session.get(Article, article_id)
        if not article:
            raise HTTPException(status_code=404, detail="Article not found")

        return _article_response(article)
