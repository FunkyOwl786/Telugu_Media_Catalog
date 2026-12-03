"""Pluggable release website source adapters."""

from scraper.sources.base import BaseSource, SourceItem
from scraper.sources.movierulz import MovieRulzSource
from scraper.sources.tamilmv import TamilMVSource, build_sources

__all__ = ["BaseSource", "MovieRulzSource", "SourceItem", "TamilMVSource", "build_sources"]
