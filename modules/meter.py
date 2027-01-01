"""Measure SDK calls without persisting prompts, media, responses or keys."""
import logging
from modules import gemini_limits
from modules.operations import Ops


def counts(event):
    usage = getattr(event, "usage_metadata", None) or getattr(event, "usage", None)
    if usage is None:
        usage = getattr(getattr(event, "interaction", None), "usage", None)
    if usage is None:
        return None
    incoming = getattr(usage,"prompt_token_count",None)
    if incoming is None:
        incoming = getattr(usage,"total_input_tokens",None)
    outgoing = getattr(usage,"candidates_token_count",None)
    if outgoing is not None:
        outgoing += getattr(usage,"thoughts_token_count",0) or 0
    else:
        outgoing = getattr(usage,"total_output_tokens",None)
    return incoming, outgoing


def measured(call, *, _key="", **kwargs):
    model = kwargs.get("model","unknown")
    operation = getattr(call, "__name__", "generate_content")
    gemini_limits.check(_key, model)

    def save(usage, failed):
        try:
            Ops().record(model,operation,*(usage or (None,None)),failed)
        except Exception:
            logging.warning("Could not persist AI usage")

    try:
        response = call(**kwargs)
    except Exception as exc:
        save(None,True)
        gemini_limits.handle_error(_key, model, exc)
        raise
    if operation != "generate_content_stream" and not kwargs.get("stream"):
        save(counts(response),False)
        return response

    def events():
        usage = None
        failed = True
        try:
            for event in response:
                usage = counts(event) or usage
                yield event
            failed = False
        except Exception as exc:
            gemini_limits.handle_error(_key, model, exc)
            raise
        finally:
            save(usage,failed)
    return events()
