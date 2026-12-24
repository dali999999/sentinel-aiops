"""Traces distribuées avec OpenTelemetry."""
import os

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_initialised = False


def setup_tracing(app: FastAPI, service: str, version: str) -> None:
    global _initialised
    if not _initialised:
        resource = Resource.create({"service.name": service, "service.version": version})
        provider = TracerProvider(resource=resource)
        # Export seulement si un collecteur est configuré (variable standard OTel).
        if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)
        # Les appels HTTP sortants (vers les autres services) propagent la trace
        HTTPXClientInstrumentor().instrument()
        _initialised = True
    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz,metrics")
