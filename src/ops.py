"""Optional broker hints, usage telemetry and bounded provider backoff."""
from contextlib import contextmanager
import json
import logging
import os
from threading import Lock
from time import monotonic

from langchain_core.callbacks import BaseCallbackHandler
from opentelemetry import trace

if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
tracer = trace.get_tracer("support")
lock = Lock()
failures, until = 0, 0


totals = {}


def record_usage(span, model, inputs, outputs):
    global failures
    span.set_attribute("input_tokens", inputs)
    span.set_attribute("output_tokens", outputs)
    with lock:
        failures = 0
        row = totals.setdefault(model, dict(calls=0, input_tokens=0, output_tokens=0))
        row["calls"] += 1
        row["input_tokens"] += inputs
        row["output_tokens"] += outputs
        prices = json.loads(os.getenv("MODEL_USD_PER_MILLION", "{}")).get(model)
        if prices and len(prices) == 2:
            cost = (inputs * prices[0] + outputs * prices[1]) / 1e6
            row["estimated_usd"] = row.get("estimated_usd", 0) + cost
            span.set_attribute("estimated_usd", cost)


class Usage(BaseCallbackHandler):
    def on_llm_end(self, response, **kwargs):
        global failures
        with lock:
            failures = 0
        message = response.generations[0][0].message
        usage = message.usage_metadata or {}
        model = message.response_metadata.get("model_name", "unknown")
        with tracer.start_as_current_span("model.usage") as span:
            span.set_attribute("model", model)
            counts = [usage.get(k + "_tokens", 0) for k in ("input", "output")]
            for key, value in zip(("input_tokens", "output_tokens"), counts):
                span.set_attribute(key, value)
            rates = json.loads(os.getenv("MODEL_USD_PER_MILLION", "{}")).get(model)
            if rates and len(rates) == 2:
                span.set_attribute("estimated_usd", sum(n*r for n, r in zip(counts, rates))/1e6)

    def on_llm_error(self, error, **kwargs):
        global failures, until
        with lock:
            failures += 1
            if failures >= 5:
                until = monotonic() + 30


def callbacks():
    with lock:
        if monotonic() < until:
            raise RuntimeError("Provider cooling down")
    return [Usage()]


@contextmanager
def channel():
    import pika
    params = pika.URLParameters(os.environ["AMQP_URL"])
    params.socket_timeout = 2
    params.stack_timeout = 4
    params.blocked_connection_timeout = 3
    conn = pika.BlockingConnection(params)
    try:
        ch = conn.channel()
        ch.queue_declare(queue="support", durable=True)
        yield ch
    finally:
        conn.close()


def notify(key):
    if not os.getenv("AMQP_URL"):
        return
    try:
        if os.getenv("REDIS_URL"):
            from redis import Redis
            with Redis.from_url(os.environ["REDIS_URL"], socket_timeout=1,
                                socket_connect_timeout=1) as cache:
                if not cache.set("support:" + key, "1", nx=True, ex=60):
                    return
        import pika
        with channel() as ch:
            ch.basic_publish("", "support", key.encode(), properties=pika.BasicProperties(delivery_mode=2))
    except Exception:
        logging.warning("Queue hint unavailable. Database polling remains active.")


def hint():
    if os.getenv("AMQP_URL"):
        try:
            with channel() as ch:
                method, _, body = ch.basic_get("support", auto_ack=True)
                if method:
                    return body.decode()
        except Exception:
            logging.warning("Broker unavailable. Polling database.")
    return None
