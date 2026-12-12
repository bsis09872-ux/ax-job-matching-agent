"""Exceptions shared across layers. No business rules live here."""


class JobMatchingError(Exception):
    """Base class for errors raised by this service."""


class ConfigurationError(JobMatchingError):
    """Settings or wiring do not allow the requested operation."""


class PrivateResourceUnavailable(ConfigurationError):
    """A private policy resource required by this run is missing."""


class PolicyError(JobMatchingError):
    """A policy document exists but cannot be used."""


class PromptUnavailable(JobMatchingError):
    """A managed prompt could not be fetched."""
