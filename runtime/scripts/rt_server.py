#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The Runtime dispatcher: two entrypoints, one plan path, no self-declared authority.

AUTHORITY IS THE REGISTRY. The agent entrypoint does not build the host methods
at all — ``plan/apply`` on an agent connection is ``unknown_method`` because it
is genuinely absent, not because a permission check said no (orchestrator
decision D8/§3). A ``client_role`` (or any other) member in a request is a
field the protocol does not define and is refused as ``unknown_field``; under
the ``ignore`` policy it is dropped. Neither path can reach a host method.

The design doc worried that registry-absence loses the distinction between
"this build cannot" and "you may not" (docs/runtime-protocol-v0.md §4). It is
recovered without a permission check: an ``unknown_method`` error names
``knownOnHostEntry`` when the method exists in the host table.

This module owns transport only. Every operation lives in ``rt_core`` so the
CLI and the MCP adapter reach the same objects (Phase 2).
"""
from __future__ import annotations

import concurrent.futures
import contextvars
import queue
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rt_apply import Cancelled  # noqa: E402
from rt_codes import (  # noqa: E402
    DEFAULT_EVENT_POLL_MS,
    IMPL_VERSION,
    MAX_EVENTS_PER_POLL,
    MAX_EVENT_POLL_MS,
    MAX_FRAME_BYTES,
    MAX_SUBSCRIPTIONS,
    MIN_EVENT_POLL_MS,
    PROTOCOL_VERSION,
    RpcError,
)
from rt_core import (  # noqa: E402
    AGENT_METHODS,
    HOST_ONLY_METHODS,
    METHODS,
    PROTOCOL_ONLY_METHODS,
    RuntimeCore,
)
from rt_engine import (  # noqa: E402
    CancelRegistry,
    bind_cancel_context,
    validate_child_python,
)
from rt_jsonl import (  # noqa: E402
    READ_EOF,
    READ_LINE,
    READ_OVERSIZE,
    FrameWriter,
    StrictJsonError,
    decode_frame,
    log,
    read_raw_frame,
)

ENTRIES = ("host", "agent")
#: Launch-time identities a connection can carry. Set by whoever STARTS the
#: runtime process (``serve.py --provider-identity``), never by a request.
PROVIDER_IDENTITIES = ("mock",)
UNKNOWN_FIELD_POLICIES = ("reject", "ignore")

_REQUEST_MEMBERS = {"kind", "id", "method", "params"}
_CANCEL_MEMBERS = {"kind", "id"}

#: Bounded worker pool defaults. Lightweight metadata and control RPCs run on
#: the fast lane; subprocess-backed RPCs run on the slow lane so a long child
#: never head-of-line blocks interactive UI traffic.
DEFAULT_FAST_WORKERS = 4
DEFAULT_SLOW_WORKERS = 4
SHUTDOWN_TIMEOUT_SECONDS = 5.0

#: Every method in ``rt_core.METHODS`` maps to one default lane.
#: ``capabilities/list`` routes dynamically to ``slow`` when
#: ``params.probeRenderers`` is ``True``.
FAST_METHODS: frozenset[str] = frozenset({
    "initialize",
    "capabilities/list",
    "session/list",
    "plan/propose",
    "plan/get",
    "approval/request",
    "approval/get",
    "candidate/list",
    "receipt/read",
    "event/poll",
    "module/list",
    "event/subscribe",
    "event/unsubscribe",
    "workspace/openPath",
    "approval/resolve",
})

SLOW_METHODS: frozenset[str] = frozenset({
    "document/inspect",
    "document/readRegion",
    "plan/validate",
    "plan/apply",
    "candidate/compare",
    "document/render",
    "document/renderPrepare",
    "document/pageGeometry",
    "document/pageView",
    "module/check",
})

_POST_SEND: contextvars.ContextVar[list | None] = contextvars.ContextVar(
    "rigorloom_post_send", default=None)


def _object(value, allowed: set[str], *, required: tuple[str, ...] = (),
            where: str = "params", policy: str = "reject") -> dict:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise RpcError("invalid_params", f"{where} must be an object")
    unknown = sorted(set(value) - allowed)
    if unknown:
        if policy == "reject":
            raise RpcError("unknown_field",
                           f"{where} carries fields this method does not define",
                           where=where, unknown=unknown, allowed=sorted(allowed))
        value = {key: item for key, item in value.items() if key in allowed}
    missing = [name for name in required if name not in value]
    if missing:
        raise RpcError("invalid_params", f"{where} is missing required fields",
                       where=where, missing=missing)
    return value


def _text(value, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise RpcError("invalid_params", f"{name} must be a non-empty string")
    return value


class RuntimeServer:
    def __init__(self, *, entry: str, root: Path, engine_root: Path | None = None,
                 stdin=None, stdout=None, provider_identity: str | None = None,
                 fast_workers: int = DEFAULT_FAST_WORKERS,
                 slow_workers: int = DEFAULT_SLOW_WORKERS):
        if entry not in ENTRIES:
            raise ValueError(f"entry must be one of {ENTRIES}")
        if provider_identity is not None and provider_identity not in PROVIDER_IDENTITIES:
            raise ValueError(f"provider_identity must be one of {PROVIDER_IDENTITIES}")
        if fast_workers < 1 or slow_workers < 1:
            raise ValueError("fast_workers and slow_workers must be >= 1")
        self.entry = entry
        # The provenance every plan proposed on this connection carries. A
        # ``proposer`` string in a request is a label; this is the identity of
        # the provider that was launched, and only the launcher sets it.
        self.provider_identity = provider_identity
        self.core = RuntimeCore(root, engine_root)
        self._in = stdin if stdin is not None else sys.stdin.buffer
        self._write_lock = threading.Lock()
        self.out = FrameWriter(stdout if stdout is not None else sys.stdout.buffer,
                               self._write_lock)
        self.initialized = False
        self.unknown_field_policy = "reject"
        self.client = None
        self._seen_ids: set = set()
        self._cancelled: set = set()
        self._cancel_registry = CancelRegistry()
        self._state_lock = threading.Lock()
        self._subscriptions: dict = {}
        self._subscription_lock = threading.Lock()
        self._poller: threading.Thread | None = None
        self._stop = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False
        self._inflight: set[concurrent.futures.Future] = set()
        self._inflight_lock = threading.Lock()
        self._fast_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=fast_workers, thread_name_prefix="rt-fast")
        self._slow_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=slow_workers, thread_name_prefix="rt-slow")
        self._methods = self._build_registry()
        self._lanes = self._build_lanes()

    # -- registries ---------------------------------------------------------
    def _agent_methods(self) -> dict:
        methods = {
            "initialize": self._m_initialize,
            "capabilities/list": self._m_capabilities,
            "session/list": self._m_session_list,
            "document/inspect": self._m_document_inspect,
            "document/readRegion": self._m_document_read_region,
            "plan/propose": self._m_plan_propose,
            "plan/validate": self._m_plan_validate,
            "plan/get": self._m_plan_get,
            "approval/request": self._m_approval_request,
            "approval/get": self._m_approval_get,
            "candidate/list": self._m_candidate_list,
            "candidate/compare": self._m_candidate_compare,
            "receipt/read": self._m_receipt_read,
            "document/render": self._m_document_render,
            "document/pageGeometry": self._m_document_page_geometry,
            "event/poll": self._m_event_poll,
            "module/list": self._m_module_list,
            "module/check": self._m_module_check,
        }
        # One roster (rt_core.AGENT_METHODS). Adding a handler without listing
        # it there — or the reverse — must be loud, because the MCP adapter
        # derives its whole tool surface from that tuple.
        assert set(methods) == set(AGENT_METHODS), (
            "agent handler map and rt_core.AGENT_METHODS disagree: "
            f"{sorted(set(methods) ^ set(AGENT_METHODS))}")
        return methods

    def _protocol_only_methods(self) -> dict:
        """Agent-safe, but push-shaped: registered on both JSONL entries."""
        methods = {
            "event/subscribe": self._m_event_subscribe,
            "event/unsubscribe": self._m_event_unsubscribe,
        }
        assert set(methods) == set(PROTOCOL_ONLY_METHODS), (
            "protocol-only handler map and rt_core.PROTOCOL_ONLY_METHODS "
            f"disagree: {sorted(set(methods) ^ set(PROTOCOL_ONLY_METHODS))}")
        return methods

    def _host_only_methods(self) -> dict:
        methods = {
            "workspace/openPath": self._m_open_path,
            "approval/resolve": self._m_approval_resolve,
            "plan/apply": self._m_plan_apply,
            "document/renderPrepare": self._m_document_render_prepare,
            "document/pageView": self._m_document_page_view,
        }
        assert set(methods) == set(HOST_ONLY_METHODS), (
            "host handler map and rt_core.HOST_ONLY_METHODS disagree: "
            f"{sorted(set(methods) ^ set(HOST_ONLY_METHODS))}")
        return methods

    def _build_registry(self) -> dict:
        methods = self._agent_methods()
        methods.update(self._protocol_only_methods())
        if self.entry == "host":
            methods.update(self._host_only_methods())
        return methods

    def _build_lanes(self) -> dict[str, str]:
        """Validate that every method in ``rt_core.METHODS`` maps to one lane."""
        overlap = FAST_METHODS & SLOW_METHODS
        assert not overlap, (
            f"FAST_METHODS and SLOW_METHODS overlap: {sorted(overlap)}")
        mapped = FAST_METHODS | SLOW_METHODS
        assert mapped == set(METHODS), (
            "lane map and rt_core.METHODS disagree: "
            f"{sorted(mapped ^ set(METHODS))}")
        lanes = {name: "fast" for name in FAST_METHODS}
        lanes.update({name: "slow" for name in SLOW_METHODS})
        return lanes

    def _lane_for(self, frame: dict) -> str:
        method = frame.get("method")
        if method == "capabilities/list":
            params = frame.get("params")
            if isinstance(params, dict) and params.get("probeRenderers") is True:
                return "slow"
            return "fast"
        return self._lanes.get(method, "fast")

    def host_method_names(self) -> list[str]:
        return sorted(self._host_only_methods())

    # backwards-compatible accessors for the modules and tests that had them
    @property
    def store(self):
        return self.core.store

    @property
    def tools(self):
        return self.core.tools

    # -- loop ---------------------------------------------------------------
    def _read_loop(self, inbox: "queue.Queue") -> None:
        while True:
            kind, raw = read_raw_frame(self._in, MAX_FRAME_BYTES)
            if kind == READ_EOF:
                inbox.put(("eof", None))
                return
            if kind == READ_OVERSIZE:
                inbox.put(("bad", None, RpcError(
                    "frame_too_large",
                    f"a frame exceeded the {MAX_FRAME_BYTES}-byte cap and was "
                    "refused without being parsed",
                    limit=MAX_FRAME_BYTES)))
                continue
            assert kind == READ_LINE
            try:
                frame = decode_frame(raw)
            except StrictJsonError as exc:
                inbox.put(("bad", None, RpcError(exc.code, exc.detail)))
                continue
            if frame.get("kind") == "cancel":
                unknown = sorted(set(frame) - _CANCEL_MEMBERS)
                if unknown:
                    inbox.put(("bad", frame.get("id"), RpcError(
                        "unknown_field", "cancel frames carry only kind and id",
                        unknown=unknown)))
                    continue
                req_id = frame.get("id")
                if isinstance(req_id, (str, int)) and not isinstance(req_id, bool):
                    with self._state_lock:
                        self._cancelled.add(req_id)
                    self._cancel_registry.cancel(req_id)
                continue
            inbox.put(("frame", frame))

    def _submit(self, frame: dict) -> None:
        pool = (self._slow_pool if self._lane_for(frame) == "slow"
                else self._fast_pool)
        try:
            future = pool.submit(self._handle, frame)
        except RuntimeError:
            return
        with self._inflight_lock:
            self._inflight.add(future)
        future.add_done_callback(self._discard_inflight)

    def _discard_inflight(self, future: concurrent.futures.Future) -> None:
        with self._inflight_lock:
            self._inflight.discard(future)

    def serve(self) -> int:
        inbox: "queue.Queue" = queue.Queue()
        reader = threading.Thread(target=self._read_loop, args=(inbox,), daemon=True)
        reader.start()
        try:
            while True:
                item = inbox.get()
                if item[0] == "eof":
                    break
                if item[0] == "bad":
                    self.out.fail(item[1], item[2])
                    continue
                frame = item[1]
                if not self.initialized:
                    # Execute initialize (and any pre-initialize refusals)
                    # synchronously so self.initialized, self.unknown_field_policy,
                    # and self.client are immutable during concurrent execution.
                    self._handle(frame)
                else:
                    self._submit(frame)
        finally:
            self.shutdown()
        return 0

    def shutdown(self, timeout: float = SHUTDOWN_TIMEOUT_SECONDS) -> None:
        """Cancel active children, stop worker pools, and stop the poller."""
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        self._stop.set()
        self._cancel_registry.cancel_all()
        self._fast_pool.shutdown(wait=False, cancel_futures=True)
        self._slow_pool.shutdown(wait=False, cancel_futures=True)
        with self._inflight_lock:
            pending = list(self._inflight)
        if pending:
            concurrent.futures.wait(pending, timeout=timeout)
        with self._subscription_lock:
            poller = self._poller
        if poller is not None and poller.is_alive():
            poller.join(timeout=timeout)

    # -- one request --------------------------------------------------------
    def _handle(self, frame: dict) -> None:
        frame_id = frame.get("id")
        if frame.get("kind") != "request":
            self.out.fail(frame_id, RpcError(
                "frame_malformed",
                "a client sends only request and cancel frames",
                kind=frame.get("kind")))
            return
        unknown = sorted(set(frame) - _REQUEST_MEMBERS)
        if unknown:
            self.out.fail(frame_id, RpcError(
                "unknown_field", "request frames carry only kind, id, method, params",
                unknown=unknown, allowed=sorted(_REQUEST_MEMBERS)))
            return
        if not isinstance(frame_id, (str, int)) or isinstance(frame_id, bool):
            self.out.fail(None, RpcError("frame_malformed",
                                         "id must be a string or an integer"))
            return
        method = frame.get("method")
        if not isinstance(method, str):
            self.out.fail(frame_id, RpcError("frame_malformed",
                                             "method must be a string"))
            return
        with self._state_lock:
            if frame_id in self._seen_ids:
                self.out.fail(frame_id, RpcError(
                    "duplicate_request_id",
                    "this id was already used on this connection", id=frame_id))
                return
            self._seen_ids.add(frame_id)
            already_cancelled = frame_id in self._cancelled

        post_send: list = []
        post_send_token = _POST_SEND.set(post_send)
        try:
            with bind_cancel_context(self._cancel_registry, frame_id):
                if already_cancelled:
                    raise Cancelled()
                if not self.initialized and method != "initialize":
                    raise RpcError("not_initialized",
                                   "send initialize before any other method",
                                   method=method)
                handler = self._methods.get(method)
                if handler is None:
                    raise RpcError(
                        "unknown_method", f"this build has no method {method!r}",
                        method=method, entry=self.entry,
                        known=sorted(self._methods),
                        knownOnHostEntry=method in HOST_ONLY_METHODS)
                params = frame.get("params")
                if params is not None and not isinstance(params, dict):
                    raise RpcError("invalid_params", "params must be an object")
                result = handler(params or {}, frame_id)
        except Cancelled:
            self.out.fail(frame_id, RpcError("cancelled",
                                             "request cancelled by the client",
                                             id=frame_id))
        except RpcError as exc:
            self.out.fail(frame_id, exc)
        except Exception:  # noqa: BLE001 - one bug must not kill the connection
            log("runtime internal error:\n" + traceback.format_exc())
            self.out.fail(frame_id, RpcError("internal_error",
                                             "the Runtime failed to serve this "
                                             "request; see stderr"))
        else:
            self.out.respond(frame_id, result)
            # Anything that must reach the client AFTER its response — a
            # subscription's replay, for one. Starting a poller inside the
            # handler would race the response out of order.
            for hook in post_send:
                try:
                    hook()
                except Exception:  # noqa: BLE001
                    log("post-send hook failed:\n" + traceback.format_exc())
        finally:
            _POST_SEND.reset(post_send_token)

    def _checkpoint(self, request_id):
        def tick():
            if self._cancel_registry.is_cancelled(request_id):
                raise Cancelled()
            with self._state_lock:
                cancelled = request_id in self._cancelled
            if cancelled:
                raise Cancelled()
        return tick

    # -- methods: parameter validation, then straight to the core ------------
    def _m_initialize(self, params: dict, _id) -> dict:
        if self.initialized:
            raise RpcError("already_initialized",
                           "this connection is already initialized")
        params = _object(params, {"protocolVersion", "client", "unknownFieldPolicy"},
                         required=("protocolVersion",), where="initialize.params",
                         policy="reject")
        version = params["protocolVersion"]
        if version != PROTOCOL_VERSION:
            raise RpcError("protocol_version_unsupported",
                           f"this Runtime speaks protocol {PROTOCOL_VERSION!r} only",
                           offered=version, supported=[PROTOCOL_VERSION])
        policy = params.get("unknownFieldPolicy", "reject")
        if policy not in UNKNOWN_FIELD_POLICIES:
            raise RpcError("invalid_params",
                           f"unknownFieldPolicy must be one of "
                           f"{list(UNKNOWN_FIELD_POLICIES)}", offered=policy)
        client = _object(params.get("client"), {"name", "version"},
                         where="initialize.params.client", policy="reject")
        # A broken RIGORLOOM_CHILD_PYTHON is a misconfiguration the operator
        # must meet here, not twenty seconds into the first inspect.
        validate_child_python()
        self.unknown_field_policy = policy
        self.client = client
        self.initialized = True
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "implVersion": IMPL_VERSION,
            "entry": self.entry,
            "unknownFieldPolicy": policy,
            "capabilities": self.core.capability_snapshot(
                methods=list(self._methods)),
        }

    def _capability_snapshot(self) -> dict:
        """Kept for callers that used it before the core existed."""
        return self.core.capability_snapshot(methods=list(self._methods))

    def _m_capabilities(self, params: dict, _id) -> dict:
        params = _object(params, {"probeRenderers"},
                         where="capabilities/list.params",
                         policy=self.unknown_field_policy)
        probe = params.get("probeRenderers", False)
        if not isinstance(probe, bool):
            raise RpcError("invalid_params", "probeRenderers must be a boolean")
        return self.core.capabilities(entry=self.entry,
                                      methods=list(self._methods),
                                      probe_renderers=probe)

    def _m_open_path(self, params: dict, _id) -> dict:
        params = _object(params, {"path"}, required=("path",),
                         where="workspace/openPath.params",
                         policy=self.unknown_field_policy)
        return self.core.open_path(params["path"])

    def _m_session_list(self, params: dict, _id) -> dict:
        _object(params, set(), where="session/list.params",
                policy=self.unknown_field_policy)
        return self.core.session_list()

    def _m_document_inspect(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "include"}, required=("sessionId",),
                         where="document/inspect.params",
                         policy=self.unknown_field_policy)
        include = params.get("include")
        if include is not None and not isinstance(include, list):
            raise RpcError("invalid_params", "include must be an array")
        return self.core.document_inspect(params["sessionId"], include)

    def _normalised_regions(self, regions):
        if not isinstance(regions, list):
            return regions
        return [
            _object(entry, {"table", "row", "col", "atPara"},
                    where=f"regions[{index}]",
                    policy=self.unknown_field_policy)
            if isinstance(entry, dict) else entry
            for index, entry in enumerate(regions)
        ]

    def _m_document_read_region(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "regions", "runId"},
                         required=("sessionId", "regions"),
                         where="document/readRegion.params",
                         policy=self.unknown_field_policy)
        return self.core.document_read_region(
            params["sessionId"], self._normalised_regions(params["regions"]),
            run_id=params.get("runId"))

    def _m_plan_propose(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "backend", "ops", "proposer",
                                  "baseRunId", "reverses", "declares", "replaces"},
                         required=("sessionId", "backend", "ops"),
                         where="plan/propose.params",
                         policy=self.unknown_field_policy)
        reverses = params.get("reverses")
        if reverses is not None:
            reverses = _object(reverses, {"runId"}, required=("runId",),
                               where="plan/propose.params.reverses",
                               policy=self.unknown_field_policy)
        return self.core.plan_propose(
            params["sessionId"], _text(params["backend"], "backend"),
            params["ops"], params.get("proposer") or f"{self.entry}-client",
            base_run_id=params.get("baseRunId"), reverses=reverses,
            # Field-level strictness stays with the domain: ``declares`` has one
            # allow-list (rt_plan.DECLARES_FIELDS) and one refusal, so the wire
            # and the CLI cannot drift into two dialects of the same object.
            declares=params.get("declares"),
            provenance=self.provider_identity,
            replaces=params.get("replaces"))

    def _m_plan_validate(self, params: dict, _id) -> dict:
        params = _object(params, {"planId"}, required=("planId",),
                         where="plan/validate.params",
                         policy=self.unknown_field_policy)
        return self.core.plan_validate(params["planId"])

    def _m_plan_get(self, params: dict, _id) -> dict:
        params = _object(params, {"planId"}, required=("planId",),
                         where="plan/get.params", policy=self.unknown_field_policy)
        return self.core.plan_get(params["planId"])

    def _m_approval_request(self, params: dict, _id) -> dict:
        params = _object(params, {"planId", "requestedBy"}, required=("planId",),
                         where="approval/request.params",
                         policy=self.unknown_field_policy)
        return self.core.approval_request(
            params["planId"], params.get("requestedBy") or f"{self.entry}-client")

    def _m_approval_get(self, params: dict, _id) -> dict:
        params = _object(params, {"approvalId"}, required=("approvalId",),
                         where="approval/get.params",
                         policy=self.unknown_field_policy)
        return self.core.approval_get(params["approvalId"])

    def _m_approval_resolve(self, params: dict, _id) -> dict:
        params = _object(params, {"approvalId", "planId", "planHash", "decision",
                                  "approver", "reason"},
                         required=("approvalId", "planId", "planHash", "decision"),
                         where="approval/resolve.params",
                         policy=self.unknown_field_policy)
        return self.core.approval_resolve(
            params["approvalId"], _text(params["planId"], "planId"),
            _text(params["planHash"], "planHash"),
            _text(params["decision"], "decision"),
            params.get("approver") or "host-operator",
            reason=params.get("reason"))

    def _m_plan_apply(self, params: dict, request_id) -> dict:
        params = _object(params, {"planId", "approvalId"},
                         required=("planId", "approvalId"),
                         where="plan/apply.params",
                         policy=self.unknown_field_policy)
        return self.core.plan_apply(params["planId"], params["approvalId"],
                                    checkpoint=self._checkpoint(request_id))

    def _m_candidate_list(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId"}, required=("sessionId",),
                         where="candidate/list.params",
                         policy=self.unknown_field_policy)
        return self.core.candidate_list(params["sessionId"])

    def _m_candidate_compare(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "runId", "against", "regions"},
                         required=("sessionId", "runId"),
                         where="candidate/compare.params",
                         policy=self.unknown_field_policy)
        against = params.get("against")
        if against is not None:
            against = _object(against, {"runId", "source"},
                              where="candidate/compare.params.against",
                              policy=self.unknown_field_policy)
        regions = params.get("regions")
        if regions is not None:
            regions = self._normalised_regions(regions)
        return self.core.candidate_compare(params["sessionId"], params["runId"],
                                           against=against, regions=regions)

    def _m_receipt_read(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "runId"},
                         required=("sessionId", "runId"),
                         where="receipt/read.params",
                         policy=self.unknown_field_policy)
        return self.core.receipt_read(params["sessionId"], params["runId"])

    def _m_document_render(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "page", "dpi", "runId", "inline"},
                         required=("sessionId",),
                         where="document/render.params",
                         policy=self.unknown_field_policy)
        inline = params.get("inline", True)
        if not isinstance(inline, bool):
            raise RpcError("invalid_params", "inline must be a boolean")
        return self.core.document_render(
            params["sessionId"], page=params.get("page", 0),
            dpi=params.get("dpi"), run_id=params.get("runId"), inline=inline)

    def _m_event_poll(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "after", "limit"},
                         required=("sessionId",),
                         where="event/poll.params",
                         policy=self.unknown_field_policy)
        return self.core.event_poll(params["sessionId"],
                                    after=params.get("after", -1),
                                    limit=params.get("limit"))

    def _m_module_list(self, params: dict, _id) -> dict:
        _object(params, set(), where="module/list.params",
                policy=self.unknown_field_policy)
        return self.core.module_list()

    def _m_module_check(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "module", "checkers", "runId",
                                  "timeoutSeconds"},
                         required=("sessionId", "module"),
                         where="module/check.params",
                         policy=self.unknown_field_policy)
        checkers = params.get("checkers")
        if checkers is not None and not isinstance(checkers, list):
            raise RpcError("invalid_params", "checkers must be an array")
        return self.core.module_check(
            params["sessionId"], _text(params["module"], "module"),
            checkers=checkers, run_id=params.get("runId"),
            timeout=params.get("timeoutSeconds"))

    # -- subscriptions --------------------------------------------------------
    def _m_event_subscribe(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "after", "intervalMs"},
                         required=("sessionId",),
                         where="event/subscribe.params",
                         policy=self.unknown_field_policy)
        session = self.core.store.get(params["sessionId"])
        after = params.get("after", -1)
        if not isinstance(after, int) or isinstance(after, bool):
            raise RpcError("invalid_params", "after must be an integer",
                           after=after)
        interval = params.get("intervalMs", DEFAULT_EVENT_POLL_MS)
        if (not isinstance(interval, int) or isinstance(interval, bool)
                or not MIN_EVENT_POLL_MS <= interval <= MAX_EVENT_POLL_MS):
            raise RpcError("invalid_params",
                           f"intervalMs must be between {MIN_EVENT_POLL_MS} and "
                           f"{MAX_EVENT_POLL_MS}", intervalMs=interval,
                           min=MIN_EVENT_POLL_MS, max=MAX_EVENT_POLL_MS)
        with self._subscription_lock:
            if len(self._subscriptions) >= MAX_SUBSCRIPTIONS:
                raise RpcError("subscription_limit",
                               f"a connection may hold {MAX_SUBSCRIPTIONS} "
                               "subscriptions", limit=MAX_SUBSCRIPTIONS)
            subscription_id = uuid.uuid4().hex
            self._subscriptions[subscription_id] = {
                "subscriptionId": subscription_id,
                "sessionId": session.id,
                "nextSeq": max(after + 1, 0),
                "intervalMs": interval,
            }
        # Replay and every later event go out AFTER this response, so a client
        # always learns its subscription id before the first event on it.
        hooks = _POST_SEND.get()
        if hooks is not None:
            hooks.append(self._start_poller)
        return {"subscriptionId": subscription_id, "sessionId": session.id,
                "after": after, "intervalMs": interval,
                "delivery": "notification method 'event', seq-ordered, "
                            "gap-free, replayed from after+1"}

    def _m_event_unsubscribe(self, params: dict, _id) -> dict:
        params = _object(params, {"subscriptionId"}, required=("subscriptionId",),
                         where="event/unsubscribe.params",
                         policy=self.unknown_field_policy)
        subscription_id = params["subscriptionId"]
        with self._subscription_lock:
            removed = self._subscriptions.pop(subscription_id, None)
        if removed is None:
            raise RpcError("unknown_subscription",
                           "no such subscription on this connection",
                           subscriptionId=subscription_id)
        return {"subscriptionId": subscription_id, "stopped": True,
                "deliveredThrough": removed["nextSeq"] - 1}

    def _start_poller(self) -> None:
        should_drain = False
        with self._subscription_lock:
            if self._stop.is_set():
                return
            if self._poller is not None and self._poller.is_alive():
                should_drain = True
            else:
                self._poller = threading.Thread(target=self._poll_loop, daemon=True)
                self._poller.start()
        if should_drain:
            self._drain_subscriptions()

    def _poll_loop(self) -> None:
        """Poll and diff. Bounded interval, bounded burst, no busy loop."""
        while not self._stop.is_set():
            try:
                interval = self._drain_subscriptions()
            except Exception:  # noqa: BLE001 - a poller must not kill the run
                log("event poller failed:\n" + traceback.format_exc())
                interval = DEFAULT_EVENT_POLL_MS
            if interval is None:
                interval = DEFAULT_EVENT_POLL_MS
            if self._stop.wait(interval / 1000.0):
                return
            with self._subscription_lock:
                if not self._subscriptions:
                    return

    def _drain_subscriptions(self):
        """Emit everything appended since each subscription's cursor."""
        from rt_session import read_events

        with self._subscription_lock:
            snapshot = list(self._subscriptions.values())
        interval = None
        for subscription in snapshot:
            interval = (subscription["intervalMs"] if interval is None
                        else min(interval, subscription["intervalMs"]))
            try:
                session = self.core.store.get(subscription["sessionId"])
            except RpcError:
                continue
            events, next_seq = read_events(session,
                                           after=subscription["nextSeq"] - 1,
                                           limit=MAX_EVENTS_PER_POLL)
            if not events:
                continue
            with self._subscription_lock:
                live = self._subscriptions.get(subscription["subscriptionId"])
                if live is None or live["nextSeq"] != subscription["nextSeq"]:
                    continue
                live["nextSeq"] = next_seq
            for event in events:
                self.out.notify("event", {
                    "subscriptionId": subscription["subscriptionId"],
                    "sessionId": subscription["sessionId"],
                    "event": event,
                })
        return interval

    def _m_document_render_prepare(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "runId", "timeoutSeconds"},
                         required=("sessionId",),
                         where="document/renderPrepare.params",
                         policy=self.unknown_field_policy)
        return self.core.document_render_prepare(
            params["sessionId"], run_id=params.get("runId"),
            timeout=params.get("timeoutSeconds"))

    def _m_document_page_view(self, params: dict, _id) -> dict:
        from rt_ui_doc import native_page_view

        return native_page_view(self.core.store.root, self.core.tools, params)

    def _m_document_page_geometry(self, params: dict, _id) -> dict:
        params = _object(params, {"sessionId", "page", "runId"},
                         required=("sessionId",),
                         where="document/pageGeometry.params",
                         policy=self.unknown_field_policy)
        return self.core.document_page_geometry(
            params["sessionId"], page=params.get("page", 0),
            run_id=params.get("runId"))
