__all__ = ["ConsultationAgent", "AnalysisResult"]


def __getattr__(name):
    # Offline knowledge migration must not initialize or require vision models.
    if name in __all__:
        from .main import ConsultationAgent, AnalysisResult
        return {'ConsultationAgent': ConsultationAgent, 'AnalysisResult': AnalysisResult}[name]
    raise AttributeError(name)
