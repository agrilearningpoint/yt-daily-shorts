"""Research, news gathering, source verification, and trend discovery package."""

from research.deduplication import deduplicate_articles
from research.news_collector import NewsCollector, ProcessedNewsItem
from research.rss_reader import RawArticle, RSSReader
from research.source_registry import SourceDefinition, SourceRegistry
from research.trend_discovery import TopicDetails, TrendDiscovery

__all__ = [
    "NewsCollector",
    "ProcessedNewsItem",
    "RSSReader",
    "RawArticle",
    "SourceDefinition",
    "SourceRegistry",
    "TopicDetails",
    "TrendDiscovery",
    "deduplicate_articles",
]
