"""Deterministic verification: prosody, rhyme, originality, constraints, mood."""
from .hints import SubstitutionHints
from .report import Cell, Issue, VerificationReport
from .verifier import Verifier, split_title

__all__ = ["Cell", "Issue", "SubstitutionHints", "VerificationReport", "Verifier", "split_title"]
