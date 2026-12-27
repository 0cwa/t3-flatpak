"""Resolve test-only exports by their original module and declaration names.

The upstream bundler keeps original-source section comments, but changes chunk
filenames and collision suffixes whenever dependencies move. Restrict discovery
to the server's live import graph, then require exactly one declaration in the
correct source section. An unsupported source layout fails before rewriting the
disposable archive; tests never silently bind a similarly named dependency.
"""

import importlib.util
import json
from pathlib import Path
import posixpath
import re


EFFECT = "node_modules/effect/dist/Effect.js"
AUTH = "src/provider/antigravityAuthSupport.ts"
ACP = "src/provider/acp/AntigravityAcpSupport.ts"
PREFIX = "__t3FlatpakTest_"
SECTIONS = re.compile(r"^// ([^\r\n]+\.(?:[cm]?js|tsx?))\r?$", re.MULTILINE)

# Semantic source names, not output filenames or minified export aliases.
SYMBOLS = {
    **{name: (EFFECT, name) for name in (
        "runPromise", "provide", "provideService", "gen", "succeed", "fail",
        "sync", "scoped", "map", "catch_",
    )},
    "mergeAll": ("node_modules/effect/dist/Layer.js", "mergeAll"),
    "some": ("node_modules/effect/dist/Option.js", "some"),
    "none": ("node_modules/effect/dist/Option.js", "none"),
    "nodeServices": ("node_modules/@effect/platform-node/dist/NodeServices.js", "layer"),
    "digestServices": ("node_modules/effect/dist/crypto/internal/digest.js", "layerWebCrypto"),
    "randomServices": ("node_modules/effect/dist/crypto/SecureRandom.js", "layerWebCrypto"),
    "SecureRandom": ("node_modules/effect/dist/crypto/SecureRandom.js", "SecureRandom"),
    "ChildProcessSpawner": ("node_modules/effect/dist/process/ChildProcessSpawner.js", "ChildProcessSpawner"),
    "cliArchiveTarCommand": ("packages/shared/src/cliRelease.ts", "cliArchiveTarCommand"),
    "reactorMake": ("src/orchestration-v2/PullRequestWatchReactor.ts", "make"),
    "OrchestratorV2": ("src/orchestration-v2/Orchestrator.ts", "OrchestratorV2"),
    "ProjectionStoreV2": ("src/orchestration-v2/ProjectionStore.ts", "ProjectionStoreV2"),
    "PullRequestService": ("src/pullRequest/PullRequestService.ts", "PullRequestService"),
    "ServerBrowserContexts": ("src/preview/ServerBrowserContexts.ts", "ServerBrowserContexts"),
    "captureHtmlScreenshot": ("src/htmlRender/headlessChrome.ts", "captureHtmlScreenshot"),
    "measureHtmlHeights": ("src/htmlRender/headlessChrome.ts", "measureHtmlHeights"),
    "setInputFiles": ("src/preview/ServerBrowserPage.ts", "setInputFiles"),
    **{name: (AUTH, name) for name in (
        "prepareAntigravityProfile", "buildAntigravityAcpSpawnInput",
        "resolveAntigravityInstanceDirectories", "antigravityAuthConfigIssue",
        "isAntigravitySignInRequiredError",
    )},
    "makeAntigravityAcpRuntime": (ACP, "makeAntigravityAcpRuntime"),
}


def load_patcher():
    spec = importlib.util.spec_from_file_location(
        "preview_patch", Path(__file__).resolve().parents[1] / "scripts/patch-preview-browser.py"
    )
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    return patch


def source_sections(source):
    markers = list(SECTIONS.finditer(source))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(source)
        yield marker[1], source[marker.end():end]


IDENTIFIER = r"[A-Za-z_$][A-Za-z0-9_$]*"

_MINIFIED_SINGLE_PATTERNS = {
    "mergeAll": (
        re.compile(rf"\b(mergeAll)=\(\.\.\.{IDENTIFIER}\)=>fromBuildMemo\("),
        "Layer.js declaration for mergeAll",
    ),
    "digestServices": (
        re.compile(
            rf"var Digest=class extends\s*\(?/\*#__PURE__\*/\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])effect/crypto/Digest(?P=q)\)\)?\{{\}};"
            rf"const\s+(?P<sym>{IDENTIFIER})=/\*#__PURE__\*/\s*{IDENTIFIER}\(Digest,"
        ),
        "digest.js declaration for layerWebCrypto",
    ),
    "randomServices": (
        re.compile(rf"(?P<sym>{IDENTIFIER})=/\*#__PURE__\*/\s*{IDENTIFIER}\(SecureRandom,"),
        "SecureRandom.js declaration for layerWebCrypto",
    ),
    "SecureRandom": (
        re.compile(
            rf"var (SecureRandom)=class extends\s*\(?/\*#__PURE__\*/\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])effect/crypto/SecureRandom(?P=q)\)\)?\{{\}}"
        ),
        "SecureRandom.js declaration for SecureRandom",
    ),
    "ChildProcessSpawner": (
        re.compile(
            rf"var (ChildProcessSpawner)=class extends\s*\(?/\*#__PURE__\*/\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])effect/process/ChildProcessSpawner(?P=q)\)\)?\{{\}}"
        ),
        "ChildProcessSpawner.js declaration for ChildProcessSpawner",
    ),
    "cliArchiveTarCommand": (
        re.compile(r"function (cliArchiveTarCommand)\("),
        "cliRelease.ts declaration for cliArchiveTarCommand",
    ),
    "reactorMake": (
        re.compile(rf"\b{IDENTIFIER}\(PullRequestWatchReactor,\s*(?P<sym>{IDENTIFIER})\)"),
        "PullRequestWatchReactor.ts declaration for make",
    ),
    "OrchestratorV2": (
        re.compile(
            rf"var (OrchestratorV2)=class extends\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])t3/orchestration-v2/Orchestrator/OrchestratorV2(?P=q)\)"
        ),
        "Orchestrator.ts declaration for OrchestratorV2",
    ),
    "ProjectionStoreV2": (
        re.compile(
            rf"var (ProjectionStoreV2)=class extends\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])t3/orchestration-v2/ProjectionStore/ProjectionStoreV2(?P=q)\)"
        ),
        "ProjectionStore.ts declaration for ProjectionStoreV2",
    ),
    "PullRequestService": (
        re.compile(
            rf"var (PullRequestService)=class extends\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])t3/pullRequest/PullRequestService(?P=q)\)"
        ),
        "PullRequestService.ts declaration for PullRequestService",
    ),
    "AgentPullRequestEnds": (
        re.compile(
            rf"var (AgentPullRequestEnds)=class extends\s*{IDENTIFIER}\(\)"
            rf"\((?P<q>[\"'`])t3/orchestration-v2/AgentPullRequestEnds(?P=q)\)"
        ),
        "AgentPullRequestEnds.ts declaration for AgentPullRequestEnds",
    ),
    "ServerBrowserContexts": (
        re.compile(r"var (ServerBrowserContexts)=class\{"),
        "ServerBrowserContexts.ts declaration for ServerBrowserContexts",
    ),
    "captureHtmlScreenshot": (
        re.compile(
            rf"(?P<sym>{IDENTIFIER})={IDENTIFIER}\((?P<q>[\"'`])headlessChrome\.captureHtmlScreenshot(?P=q)\)"
        ),
        "headlessChrome.ts declaration for captureHtmlScreenshot",
    ),
    # v0.1.18 renamed it measureHtmlRender: heights go to an onHeight callback.
    "measureHtmlHeights": (
        re.compile(
            rf"(?P<sym>{IDENTIFIER})={IDENTIFIER}\((?P<q>[\"'`])"
            r"headlessChrome\.(?:measureHtmlHeights|measureHtmlRender)(?P=q)\)"
        ),
        "headlessChrome.ts declaration for measureHtmlHeights or measureHtmlRender",
    ),
    "setInputFiles": (
        re.compile(r"\b(setInputFiles)=async\("),
        "ServerBrowserPage.ts declaration for setInputFiles",
    ),
    "prepareAntigravityProfile": (
        re.compile(
            rf"(?P<sym>{IDENTIFIER})={IDENTIFIER}\((?P<q>[\"'`])prepareAntigravityProfile(?P=q)\)"
        ),
        "antigravityAuthSupport.ts declaration for prepareAntigravityProfile",
    ),
    "buildAntigravityAcpSpawnInput": (
        re.compile(r"function (buildAntigravityAcpSpawnInput)\("),
        "antigravityAuthSupport.ts declaration for buildAntigravityAcpSpawnInput",
    ),
    "resolveAntigravityInstanceDirectories": (
        re.compile(
            rf"(?P<sym>{IDENTIFIER})={IDENTIFIER}\((?P<q>[\"'`])resolveAntigravityInstanceDirectories(?P=q)\)"
        ),
        "antigravityAuthSupport.ts declaration for resolveAntigravityInstanceDirectories",
    ),
    "antigravityAuthConfigIssue": (
        re.compile(r"function (antigravityAuthConfigIssue)\("),
        "antigravityAuthSupport.ts declaration for antigravityAuthConfigIssue",
    ),
    "isAntigravitySignInRequiredError": (
        re.compile(r"function (isAntigravitySignInRequiredError)\("),
        "antigravityAuthSupport.ts declaration for isAntigravitySignInRequiredError",
    ),
    "makeAntigravityAcpRuntime": (
        re.compile(
            rf"(?P<sym>{IDENTIFIER})={IDENTIFIER}\((?P<q>[\"'`])makeAntigravityAcpRuntime(?P=q)\)"
        ),
        "AntigravityAcpSupport.ts declaration for makeAntigravityAcpRuntime",
    ),
}


# Services only some supported releases have. v0.1.18's PR watch reactor needs
# AgentPullRequestEnds; older reactors do not know it.
OPTIONAL_SYMBOLS = {
    "AgentPullRequestEnds": ("src/orchestration-v2/AgentPullRequestEnds.ts", "AgentPullRequestEnds"),
}


def resolve_optional_symbols(modules, active_paths):
    bindings = {}
    for name, contract in OPTIONAL_SYMBOLS.items():
        try:
            bindings.update(resolve_symbols(modules, active_paths, {name: contract}))
        except ValueError as error:
            if not str(error).endswith("found 0"):
                raise
    return bindings


def _find_all_syntax_matches(modules, active_paths, specs, patch):
    hits = {key: [] for key in specs}
    for path in sorted(active_paths):
        source = modules[path]
        raw = {key: list(pattern.finditer(source)) for key, pattern in specs.items()}
        wanted = {patch._match_start(match) for matches in raw.values() for match in matches}
        if not wanted:
            continue
        starts = patch._syntax_offsets(source, wanted)
        for key, matches in raw.items():
            for match in matches:
                if patch._match_start(match) in starts:
                    hits[key].append((path, match))
    return hits


def _extract_namespace_symbol(namespace_text, prop_name, source_name, symbol_name):
    matches = re.findall(rf"\b{re.escape(prop_name)}:\(\)=>({IDENTIFIER})\b", namespace_text)
    if len(matches) != 1:
        raise ValueError(
            f"Runtime test needs exactly one live {source_name} declaration for {symbol_name}; "
            f"found {len(matches)}"
        )
    return matches[0]


def _resolve_minified_symbols(modules, active_paths, contracts, patch):
    specs = {
        "effect_ns": re.compile(
            rf"\b{IDENTIFIER}\(\{{[^}}]*\bisEffect:\(\)=>{IDENTIFIER}[^}}]*\}}\)"
        ),
        "option_ns": re.compile(
            rf"\b{IDENTIFIER}\(\{{[^}}]*\bisOption:\(\)=>{IDENTIFIER}[^}}]*\}}\)"
        ),
        "nodeServices_reexport": re.compile(
            rf'\bexport\s*\{{\s*(?P<target>{IDENTIFIER})\s+as\s+layer\s*\}}\s*from\s*'
            r'(?P<q>["\'`])(?P<spec>\.[^"\'`]+NodeServices[^"\'`]+)(?P=q)\s*;'
        ),
    }
    for name in contracts:
        if name in _MINIFIED_SINGLE_PATTERNS:
            specs[name] = _MINIFIED_SINGLE_PATTERNS[name][0]
    hits = _find_all_syntax_matches(modules, active_paths, specs, patch)

    bindings = {}
    need_effect = any(source_name == EFFECT for source_name, _ in contracts.values())
    if need_effect:
        if len(hits["effect_ns"]) != 1:
            raise ValueError(
                f"Runtime test needs exactly one live {EFFECT} namespace; "
                f"found {len(hits['effect_ns'])}"
            )
        effect_path, effect_match = hits["effect_ns"][0]
        effect_text = effect_match.group(0)

    need_option = any(
        source_name == "node_modules/effect/dist/Option.js"
        for source_name, _ in contracts.values()
    )
    if need_option:
        if len(hits["option_ns"]) != 1:
            raise ValueError(
                "Runtime test needs exactly one live node_modules/effect/dist/Option.js namespace; "
                f"found {len(hits['option_ns'])}"
            )
        option_path, option_match = hits["option_ns"][0]
        option_text = option_match.group(0)

    for name, (source_name, base) in contracts.items():
        if source_name == EFFECT:
            prop_name = "catch" if base == "catch_" else base
            symbol = _extract_namespace_symbol(effect_text, prop_name, source_name, base)
            bindings[name] = {"path": effect_path, "symbol": symbol, "export": PREFIX + name}
        elif source_name == "node_modules/effect/dist/Option.js":
            symbol = _extract_namespace_symbol(option_text, base, source_name, base)
            bindings[name] = {"path": option_path, "symbol": symbol, "export": PREFIX + name}
        elif name == "nodeServices":
            reexports = hits["nodeServices_reexport"]
            if len(reexports) != 1:
                raise ValueError(
                    f"Runtime test needs exactly one live {source_name} declaration for {base}; "
                    f"found {len(reexports)}"
                )
            wrapper_path, match = reexports[0]
            target_path = posixpath.normpath(
                posixpath.join(posixpath.dirname(wrapper_path), match["spec"])
            )
            if target_path not in active_paths:
                raise ValueError(
                    f"Runtime test target {target_path} for {source_name} is not active"
                )
            export_matches = patch.syntax_matches(
                modules[target_path],
                re.compile(
                    rf'\bexport\s*\{{[^}}]*\b(?P<local>{IDENTIFIER})\s+as\s+'
                    rf'{re.escape(match["target"])}\b[^}}]*\}}'
                ),
            )
            if len(export_matches) != 1:
                raise ValueError(
                    f"Runtime test needs exactly one live {source_name} declaration for {base}; "
                    f"found {len(export_matches)}"
                )
            bindings[name] = {
                "path": target_path,
                "symbol": export_matches[0]["local"],
                "export": PREFIX + name,
            }
        elif name in _MINIFIED_SINGLE_PATTERNS:
            matched = hits[name]
            if len(matched) != 1:
                raise ValueError(
                    f"Runtime test needs exactly one live {source_name} declaration for {base}; "
                    f"found {len(matched)}"
                )
            path, match = matched[0]
            symbol = match.groupdict().get("sym") or match.group(1)
            bindings[name] = {"path": path, "symbol": symbol, "export": PREFIX + name}
        else:
            raise ValueError(f"Unsupported minified runtime test contract: {name} ({source_name})")
    return bindings


def resolve_symbols(modules, active_paths, contracts=SYMBOLS):
    patch = load_patcher()
    syntax_matches = patch.syntax_matches
    sections = [
        (path, section_name, body)
        for path in sorted(active_paths)
        for section_name, body in source_sections(modules[path])
    ]
    if not sections:
        return _resolve_minified_symbols(modules, active_paths, contracts, patch)
    bindings = {}
    for name, (source_name, base) in contracts.items():
        declaration = re.compile(
            r"^(?:export\s+)?(?:const|let|var|function|class)\s+("
            + re.escape(base) + r"(?:\$\d+)?)(?![A-Za-z0-9_$])",
            re.MULTILINE,
        )
        matches = [
            (path, match[1])
            for path, section_name, body in sections
            if section_name == source_name or section_name.endswith("/" + source_name)
            for match in syntax_matches(body, declaration)
        ]
        if len(matches) != 1:
            raise ValueError(
                f"Runtime test needs exactly one live {source_name} declaration for {base}; "
                f"found {len(matches)}"
            )
        path, symbol = matches[0]
        bindings[name] = {"path": path, "symbol": symbol, "export": PREFIX + name}
    return bindings


def relative_import(source_path, target_path):
    relative = posixpath.relpath(target_path, posixpath.dirname(source_path))
    return relative if relative.startswith(".") else "./" + relative


def binding_module(bindings, names, archive_base):
    imports = {}
    for name in sorted(set(names)):
        binding = bindings[name]
        imports.setdefault(binding["path"], []).append(f'{binding["export"]} as {name}')
    return "".join(
        "import {" + ", ".join(symbols) + "} from "
        + json.dumps(archive_base.rstrip("/") + "/" + path) + ";\n"
        for path, symbols in sorted(imports.items())
    )


def build_instrumentation(resolved, archive_base):
    modules = resolved["sources"]
    active = resolved["active_paths"]
    if any(PREFIX in modules[path] for path in active):
        raise ValueError("Runtime test archive is already instrumented")
    bindings = resolve_symbols(modules, active)
    bindings.update(resolve_optional_symbols(modules, active))
    suffixes = {}
    for binding in bindings.values():
        suffixes.setdefault(binding["path"], []).append(
            f'export {{{binding["symbol"]} as {binding["export"]}}};\n'
        )

    # Exercise the shipped notification-routing block, rather than a copy of
    # its policy. Its original imports stay in scope. Only our wrapper needs a
    # newly resolved Effect.gen binding, whose upstream alias is immaterial.
    runtime = resolved["runtime"]
    source = modules[runtime]
    start = "\t\tconst noticeKind = command.notification?.source.kind;"
    end = "\t\tconst notification = command.manualContinuationOfRunId === void 0 ?"
    gen = bindings["gen"]
    if gen["path"] == runtime:
        generator = gen["symbol"]
    else:
        generator = PREFIX + "policyGen"
        suffixes.setdefault(runtime, []).append(
            f'import {{{gen["export"]} as {generator}}} from '
            + json.dumps(relative_import(runtime, gen["path"])) + ";\n"
        )
    policy_export = PREFIX + "prWatchDelivery"
    if source.count(start) == 1 and source.count(end) == 1 and source.index(end) > source.index(start):
        policy = source[source.index(start):source.index(end)]
        pr_watch_delivery_uses_pull_request = "notification.source.pullRequest" in policy
        suffixes.setdefault(runtime, []).append(
            f"export const {policy_export} = (input) => {generator}(function* () {{\n"
            "const {command, projection, providerSessions, stopReachedRun, freshContext, delegatedCompletion} = input;\n"
            "let dispatchMode = input.dispatchMode;\n"
            + policy + "\nreturn dispatchMode;\n});\n"
        )
    else:
        patch = load_patcher()
        start_pattern = re.compile(
            rf'(?:const|let)\s+(?P<noticeKind>{IDENTIFIER})=(?P<command>{IDENTIFIER})\.notification\?\.source\.kind,'
            rf'(?P<goalNotice>{IDENTIFIER})='
        )
        start_matches = patch.syntax_matches(source, start_pattern)
        if len(start_matches) != 1:
            raise ValueError("Runtime test needs exactly one notification routing block")
        start_match = start_matches[0]
        command_var = start_match["command"]
        end_pattern = re.compile(
            rf'(?:const|let)\s+{IDENTIFIER}={re.escape(command_var)}\.manualContinuationOfRunId===void 0\?'
        )
        end_matches = patch.syntax_matches(source, end_pattern)
        if len(end_matches) != 1 or end_matches[0].start() <= start_match.start():
            raise ValueError("Runtime test needs exactly one notification routing block")
        policy = source[start_match.start():end_matches[0].start()]
        pr_watch_delivery_uses_pull_request = "notification.source.pullRequest" in policy

        def extract_one(pattern):
            found = list(re.finditer(pattern, policy))
            if len(found) != 1:
                raise ValueError("Runtime test needs exactly one notification routing block")
            return found[0]

        fresh_var = extract_one(
            rf'if\(!(?P<fresh>{IDENTIFIER})&&{re.escape(command_var)}\.steerFollowUpOfRunId===void 0'
        )["fresh"]
        delegated_var = extract_one(rf'\((?P<delegated>{IDENTIFIER})===void 0\?')["delegated"]
        projection_var = extract_one(rf'(?P<projection>{IDENTIFIER})\.subagents\.find\(')["projection"]
        sessions_var = extract_one(rf'yield\*(?P<sessions>{IDENTIFIER})\.get\(')["sessions"]
        stop_var = extract_one(
            rf'yield\*(?P<stop>{IDENTIFIER})\({re.escape(command_var)},{re.escape(command_var)}\.threadId,'
        )["stop"]
        mode_var = extract_one(
            rf'\((?P<mode>{IDENTIFIER})=\{{type:(?P<q>["\'`])steer_active(?P=q),targetRunId:'
        )["mode"]
        # v0.1.18 also routes launch completions, from a flag computed before
        # the block (``k=isLaunchCompletion(command)``); recompute it the same way.
        launch_setup = ""
        launch_uses = list(re.finditer(
            rf'{re.escape(start_match["noticeKind"])}===(?P<q>["\'`])delegated_task(?P=q)\|\|'
            rf'(?P<launch>{IDENTIFIER})\|\|{re.escape(start_match["goalNotice"])}\b',
            policy,
        ))
        if len(launch_uses) > 1:
            raise ValueError("Runtime test needs exactly one notification routing block")
        if launch_uses:
            launch_var = launch_uses[0]["launch"]
            definitions = list(re.finditer(
                rf'(?<![A-Za-z0-9_$.]){re.escape(launch_var)}=(?P<fn>isLaunchCompletion)'
                rf'\({re.escape(command_var)}\)',
                source[:start_match.start()],
            ))
            if not definitions:
                raise ValueError("Runtime test needs the launch completion flag of the routing block")
            launch_setup = f"const {launch_var} = {definitions[-1]['fn']}({command_var});\n"
        suffixes.setdefault(runtime, []).append(
            f"export const {policy_export} = (input) => {generator}(function* () {{\n"
            f"const {{command: {command_var}, projection: {projection_var}, providerSessions: {sessions_var}, "
            f"stopReachedRun: {stop_var}, freshContext: {fresh_var}, delegatedCompletion: {delegated_var}}} = input;\n"
            + launch_setup +
            f"let {mode_var} = input.dispatchMode;\n"
            + policy + f"\nreturn {mode_var};\n}});\n"
        )

    preview_names = [
        "ServerBrowserContexts", "captureHtmlScreenshot", "measureHtmlHeights",
        "setInputFiles", "nodeServices", "runPromise", "provide",
    ]
    preview = binding_module(bindings, preview_names, archive_base) + (
        "export {ServerBrowserContexts, captureHtmlScreenshot, measureHtmlHeights, "
        "setInputFiles, nodeServices as previewTestNodeServices, runPromise, provide};\n"
    )
    pr_fields = {
        "make": "reactorMake", **{name: name for name in (
            "OrchestratorV2", "ProjectionStoreV2", "PullRequestService", "SecureRandom",
            "provideService", "gen", "succeed", "fail", "sync",
        )},
        **{name: name for name in OPTIONAL_SYMBOLS if name in bindings},
    }
    pr = binding_module(bindings, [*pr_fields.values(), "runPromise", "some", "none"], archive_base)
    pr += "export {runPromise};\nexport const t = {" + ", ".join(
        f"{key}: {value}" for key, value in pr_fields.items()
    ) + "};\nexport const option = {some, none};\n"
    pr += f"export {{{policy_export} as prWatchDeliveryTest}} from " + json.dumps(
        archive_base.rstrip("/") + "/" + runtime
    ) + ";\n"
    pr += f"export const prWatchDeliveryUsesPullRequest = {json.dumps(pr_watch_delivery_uses_pull_request)};\n"

    agy_fields = {name: name for name in (
        "prepareAntigravityProfile", "buildAntigravityAcpSpawnInput",
        "resolveAntigravityInstanceDirectories",
        "antigravityAuthConfigIssue", "isAntigravitySignInRequiredError",
        "makeAntigravityAcpRuntime", "ChildProcessSpawner", "cliArchiveTarCommand",
        "gen", "scoped", "map", "succeed",
    )}
    agy_fields["catch"] = "catch_"
    agy = binding_module(bindings, [
        *agy_fields.values(), "runPromise", "provide", "mergeAll", "nodeServices",
        "digestServices", "randomServices",
    ], archive_base)
    agy += "export {runPromise, provide};\nexport const t = {" + ", ".join(
        f"{key}: {value}" for key, value in agy_fields.items()
    ) + "};\nexport const services = mergeAll(nodeServices, digestServices, randomServices);\n"

    replacements = {
        path: (modules[path] + "\n" + "".join(suffix)).encode()
        for path, suffix in suffixes.items()
    }
    return replacements, {
        "preview-test-bindings.mjs": preview,
        "pr-watch-test-bindings.mjs": pr,
        "antigravity-test-bindings.mjs": agy,
    }


def instrument_archive(archive, output_directory, archive_base):
    patch = load_patcher()
    resolved = patch.resolve_archive(archive)
    replacements, generated = build_instrumentation(resolved, archive_base)
    patch.rewrite_archive(archive, replacements)
    output_directory.mkdir(parents=True, exist_ok=True)
    for filename, source in generated.items():
        (output_directory / filename).write_text(source)
