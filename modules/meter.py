"""Measure SDK calls without persisting prompts, media, responses or keys."""
import logging
from modules import gemini_limits, api_quota
from modules.operations import Ops


def _settings_for(path):
    from config.settings import Settings
    return Settings(db_path=path)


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


def measured(call, *, _key="", _route="", _db_path=None, **kwargs):
    model = kwargs.get("model","unknown")
    operation = getattr(call, "__name__", "generate_content")
    path=_db_path or gemini_limits.Settings().db_path
    gemini_limits.admit(_key, model,path)
    if _route in ("retry","fallback"):
        api_quota.route_event(path,_route,"SDK request")

    def save(usage, failed, reason=""):
        try:
            ops=Ops() if _db_path is None else Ops(_settings_for(path))
            ops.record(model,operation,*(usage or (None,None)),failed,reason)
        except Exception:
            logging.warning("Could not persist AI usage")

    try:
        response = call(**kwargs)
    except Exception as exc:
        save(None,True,gemini_limits.category(exc))
        gemini_limits.handle_error(_key, model, exc,path)
        raise
    if operation != "generate_content_stream" and not kwargs.get("stream"):
        save(counts(response),False)
        return response

    def events():
        usage = None
        reason = "cancelled"
        try:
            for event in response:
                usage = counts(event) or usage
                yield event
            reason = ""
        except Exception as exc:
            reason = gemini_limits.category(exc)
            gemini_limits.handle_error(_key, model, exc,path)
            raise
        finally:
            save(usage,reason not in ("","cancelled"),reason)
    return events()
