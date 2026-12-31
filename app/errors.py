class DependencyError(Exception):
    """A remote service failed, timed out, or returned something unusable."""


class UnsafeContent(Exception):
    """Content was blocked by a guardrail or failed output validation."""
