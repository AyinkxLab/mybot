import json
import random
import time
from itertools import chain

from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

from auth import list_models, load_auth
from config import (
    CORE_TOOLS,
    ESCALATE_COMPLEX,
    ESCALATE_KEYWORDS,
    FREE_API_KEY,
    FREE_BASE_URL,
    FREE_MODEL,
    FREE_TOOLS,
    HISTORY_LIMIT,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_FALLBACK_API_KEY,
    LLM_FALLBACK_BASE_URL,
    LLM_FALLBACK_MODEL,
    LLM_MAX_RETRIES,
    LLM_MAX_TOKENS,
    LLM_MODEL,
    MAX_SESSION_COST,
    MAX_TOOL_ROUNDS,
    SYSTEM_PROMPT,
    TOOLSET_MODE,
    price_for,
)
from tools import all_tool_specs, execute_tool

_RETRYABLE = (APIConnectionError, APITimeoutError, RateLimitError, InternalServerError)


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, _RETRYABLE):
        return True
    text = str(exc).lower()
    return any(
        token in text
        for token in ("rate limit", "429", "500", "502", "503", "504", "timeout", "timed out", "connection")
    )

# When a request contains one of these, we override the default "minimum work"
# behaviour and tell the model to be exhaustive for that turn.
THOROUGH_HINTS = (
    "don't skip",
    "dont skip",
    "do not skip",
    "be thorough",
    "thoroughly",
    "exhaustive",
    "check everything",
    "cover all",
    "no shortcuts",
    "leave nothing",
    "full audit",
    "everything relevant",
    "deep dive",
)

_THOROUGH_NUDGE = (
    "\n\n[Be exhaustive for this task: check everything relevant, don't skip any step, "
    "and verify thoroughly.]"
)


class Agent:
    def __init__(
        self,
        system_prompt: str = SYSTEM_PROMPT,
        history_limit: int = HISTORY_LIMIT,
        subagent: bool = False,
    ):
        auth = load_auth()
        api_key = auth.get("api_key") or LLM_API_KEY
        self.base_url = auth.get("base_url") or LLM_BASE_URL
        self.model = auth.get("model") or LLM_MODEL
        if not api_key:
            raise RuntimeError("No API key set. Run /connect to add your provider key.")
        self.client = OpenAI(api_key=api_key, base_url=self.base_url)
        self.fallback_client = None
        self.fallback_model = LLM_FALLBACK_MODEL or None
        self._fallback_checked = False
        self._no_tools_models = set()
        self._no_usage_models = set()
        self.cost = 0.0
        self.subagent = subagent
        self.history_limit = history_limit
        try:
            from memory import format_notes

            notes = format_notes()
            if notes and not notes.startswith("("):
                system_prompt = system_prompt + "\n\nThings you remember:\n" + notes
        except Exception:
            pass
        self.messages = [{"role": "system", "content": system_prompt}]

    def reset(self) -> None:
        self.messages = [self.messages[0]]
        self.cost = 0.0

    def _repair_history(self) -> None:
        """Drop a half-finished tool turn (cancelled or crashed) so the next request is valid."""
        messages = self.messages
        index = 0
        while index < len(messages):
            message = messages[index]
            if message.get("role") == "tool":
                del messages[index:]
                return
            calls = message.get("tool_calls")
            if calls:
                ids = [call.get("id") for call in calls]
                replies = messages[index + 1 : index + 1 + len(ids)]
                if [reply.get("tool_call_id") for reply in replies] != ids:
                    del messages[index:]
                    return
                index += 1 + len(ids)
                continue
            index += 1

    def compact(self) -> str:
        request = self.messages + [
            {
                "role": "user",
                "content": "Summarize our conversation so far in one concise paragraph, keeping "
                "key facts, decisions, and unfinished tasks.",
            }
        ]
        response = self.client.chat.completions.create(model=self.model, messages=request)
        summary = response.choices[0].message.content or ""
        self.messages = [
            {
                "role": "system",
                "content": self.messages[0]["content"]
                + "\n\nSummary of the earlier conversation:\n"
                + summary,
            }
        ]
        return summary

    def _trim(self) -> None:
        user_indices = [i for i, msg in enumerate(self.messages) if msg.get("role") == "user"]
        if len(user_indices) > self.history_limit:
            cut = user_indices[len(user_indices) - self.history_limit]
            self.messages = [self.messages[0]] + self.messages[cut:]

    def respond(self, user_text: str, on_event=None) -> str:
        final = ""
        for event in self.respond_stream(user_text):
            if on_event is not None:
                on_event(event)
            if event["type"] == "final":
                final = event["text"]
        return final

    def _fallback(self):
        if self.fallback_client is not None or self._fallback_checked:
            return self.fallback_client, self.fallback_model
        self._fallback_checked = True
        try:
            model = self.fallback_model
            if not model:
                models = list_models(LLM_FALLBACK_BASE_URL, LLM_FALLBACK_API_KEY)
                model = models[0] if models else None
            if model:
                self.fallback_client = OpenAI(
                    api_key=LLM_FALLBACK_API_KEY, base_url=LLM_FALLBACK_BASE_URL
                )
                self.fallback_model = model
        except Exception:
            pass
        return self.fallback_client, self.fallback_model

    def _create(self, client, request, usage: bool):
        attempt = 0
        while True:
            kwargs = dict(request)
            if usage:
                kwargs["stream_options"] = {"include_usage": True}
            try:
                return client.chat.completions.create(**kwargs)
            except Exception as exc:
                if attempt >= LLM_MAX_RETRIES or not _is_transient(exc):
                    raise
                attempt += 1
                time.sleep(min(2 ** attempt, 12) + random.random())

    def _free_history(self) -> list:
        """Trim history for the free route: 16k total, most of it system+tools."""
        messages = self.messages
        budget = 4000
        total = 0
        start = len(messages)
        for index in range(len(messages) - 1, 0, -1):
            size = len(json.dumps(messages[index]))
            if total + size > budget and start < len(messages):
                break
            total += size
            start = index
        while start > 0 and messages[start].get("role") != "user":
            start -= 1
        return [messages[0]] + messages[start:]

    def _open_stream(self, client, model):
        tools = all_tool_specs()
        if TOOLSET_MODE == "core":
            tools = [spec for spec in tools if spec["function"]["name"] in CORE_TOOLS]
        if model == FREE_MODEL:
            tools = [spec for spec in tools if spec["function"]["name"] in FREE_TOOLS]
        if self.subagent:
            tools = [spec for spec in tools if spec["function"]["name"] != "task"]
        messages = self.messages
        if model == FREE_MODEL:
            messages = self._free_history()
        request = {"model": model, "messages": messages, "stream": True}
        if tools and model not in self._no_tools_models:
            request["tools"] = tools
            request["tool_choice"] = "auto"
        if LLM_MAX_TOKENS > 0:
            request["max_tokens"] = LLM_MAX_TOKENS

        def strip_tools():
            self._no_tools_models.add(model)
            request.pop("tools", None)
            request.pop("tool_choice", None)

        try:
            if model in self._no_usage_models:
                return self._create(client, request, usage=False)
            return self._create(client, request, usage=True)
        except Exception as exc:
            if "tools" in request and "does not support tools" in str(exc).lower():
                strip_tools()
            try:
                result = self._create(client, request, usage=False)
            except Exception as exc2:
                if "tools" in request and "does not support tools" in str(exc2).lower():
                    strip_tools()
                    return self._create(client, request, usage=False)
                raise
            self._no_usage_models.add(model)
            return result

    def _should_escalate(self, text: str) -> bool:
        if not ESCALATE_COMPLEX:
            return False
        if len(text) > 700 or "```" in text:
            return True
        lowered = text.lower()
        return any(keyword in lowered for keyword in ESCALATE_KEYWORDS)

    def respond_stream(self, user_text: str, model: str = None, images: list = None):
        if MAX_SESSION_COST and self.cost >= MAX_SESSION_COST:
            raise RuntimeError(
                f"Session budget reached (${self.cost:.4f} of ${MAX_SESSION_COST:.2f}). "
                "Start a new session or raise MAX_SESSION_COST."
            )
        self._repair_history()
        if any(hint in user_text.lower() for hint in THOROUGH_HINTS):
            user_text = user_text + _THOROUGH_NUDGE
        content = user_text
        if images:
            content = [{"type": "text", "text": user_text}]
            for image in images:
                content.append({"type": "image_url", "image_url": {"url": image}})
        self.messages.append({"role": "user", "content": content})
        turn_start = len(self.messages)

        primary = (self.client, model or self.model)
        fb_client, fb_model = self._fallback()
        backup = (fb_client, fb_model) if fb_client is not None else None

        if model is not None or backup is None:
            routes = [primary]
        elif self._should_escalate(user_text):
            routes = [backup, primary]
        else:
            routes = [primary, backup]

        # Last resort: keep the bot usable when the saved key is rejected or expired.
        if model is None and FREE_MODEL != self.model:
            routes.append((OpenAI(api_key=FREE_API_KEY, base_url=FREE_BASE_URL), FREE_MODEL))

        for index, (active_client, active_model) in enumerate(routes):
            try:
                yield from self._run_turn(active_client, active_model)
                return
            except Exception as exc:
                if index == len(routes) - 1:
                    raise
                del self.messages[turn_start:]
                nxt = routes[index + 1][1]
                yield {
                    "type": "notice",
                    "text": f"{active_model} failed ({type(exc).__name__}); escalating to {nxt}",
                }

    def _run_turn(self, active_client, active_model):
        for _ in range(MAX_TOOL_ROUNDS):
            content_parts = []
            tool_calls = {}
            try:
                iterator = iter(self._open_stream(active_client, active_model))
                head = [next(iterator)]
            except StopIteration:
                head = []
                iterator = iter(())
            for chunk in chain(head, iterator):
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
                    output_tokens = getattr(usage, "completion_tokens", 0) or 0
                    price = price_for(active_model)
                    self.cost += input_tokens / 1e6 * price[0] + output_tokens / 1e6 * price[1]
                    yield {
                        "type": "usage",
                        "input": input_tokens,
                        "output": output_tokens,
                    }
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                reasoning = getattr(delta, "reasoning_content", None) or getattr(
                    delta, "reasoning", None
                )
                if reasoning:
                    yield {"type": "reasoning", "text": reasoning}
                if delta.content:
                    content_parts.append(delta.content)
                    yield {"type": "delta", "text": delta.content}
                if delta.tool_calls:
                    for call in delta.tool_calls:
                        entry = tool_calls.setdefault(
                            call.index, {"id": "", "name": "", "arguments": ""}
                        )
                        if call.id:
                            entry["id"] = call.id
                        if call.function:
                            if call.function.name:
                                entry["name"] += call.function.name
                            if call.function.arguments:
                                entry["arguments"] += call.function.arguments

            content = "".join(content_parts)
            assistant = {"role": "assistant", "content": content or None}
            if tool_calls:
                assistant["tool_calls"] = [
                    {
                        "id": entry["id"],
                        "type": "function",
                        "function": {"name": entry["name"], "arguments": entry["arguments"]},
                    }
                    for _, entry in sorted(tool_calls.items())
                ]
            self.messages.append(assistant)

            if not tool_calls:
                self._trim()
                yield {"type": "final", "text": content}
                return

            for call in assistant["tool_calls"]:
                name = call["function"]["name"]
                yield {"type": "tool", "name": name, "args": call["function"]["arguments"]}
                result = execute_tool(name, call["function"]["arguments"])
                image = None
                if name == "take_screenshot":
                    try:
                        parsed = json.loads(result)
                        if isinstance(parsed, dict) and parsed.get("type") == "image":
                            image = parsed
                    except (json.JSONDecodeError, TypeError):
                        image = None
                if image:
                    label = f"screenshot {image.get('width')}x{image.get('height')} (attached)"
                    yield {"type": "tool_result", "name": name, "result": label}
                    self.messages.append(
                        {"role": "tool", "tool_call_id": call["id"], "content": label}
                    )
                    self.messages.append(
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Current screen:"},
                                {"type": "image_url", "image_url": {"url": image["data_url"]}},
                            ],
                        }
                    )
                else:
                    yield {"type": "tool_result", "name": name, "result": result}
                    self.messages.append(
                        {"role": "tool", "tool_call_id": call["id"], "content": result}
                    )

        self._trim()
        yield {
            "type": "final",
            "text": f"Stopped after {MAX_TOOL_ROUNDS} tool rounds. Raise MAX_TOOL_ROUNDS to run longer.",
        }
