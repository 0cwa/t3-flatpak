"""Keep compiled runtime tests portable without weakening symbol selection."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime_module_bindings as binding


class RuntimeModuleBindingTests(unittest.TestCase):
    def fixture(self, generation):
        base = "apps/server/dist/"
        entry = base + "bin.mjs"
        runtime = base + f"routing-{generation}.mjs"
        implementations = base + f"dependencies-{generation}.mjs"
        by_source = {}
        expected = {}
        for index, (name, (section, symbol)) in enumerate(binding.SYMBOLS.items()):
            renamed = f"{symbol}${generation + index}"
            expected[name] = renamed
            by_source.setdefault(section, []).append(f"const {renamed} = {index};\n")
        definitions = "".join(
            f"// ../../{section}\n" + "".join(lines)
            for section, lines in by_source.items()
        )
        source = (
            f'import "./dependencies-{generation}.mjs";\n'
            "function dispatch(command) {\n"
            "\t\tconst noticeKind = command.notification?.source.kind;\n"
            "\t\tif (noticeKind === 'pull-request-watch') dispatchMode = 'goal';\n"
            "\t\tconst notification = command.manualContinuationOfRunId === void 0 ? null : command.notification;\n"
            "}\n"
        )
        modules = {
            entry: f'import "./routing-{generation}.mjs";\n',
            runtime: source,
            implementations: definitions,
            # A stale chunk with identical declarations must never participate.
            base + "unused-old-chunk.mjs": definitions,
        }
        patch = binding.load_patcher()
        return {
            "sources": modules, "active_paths": patch.active_module_paths(modules),
            "runtime": runtime, "server": implementations,
        }, expected

    def test_renamed_chunks_and_renumbered_symbols_generate_portable_imports(self):
        for generation in (17, 640):
            with self.subTest(generation=generation):
                resolved, expected = self.fixture(generation)
                found = binding.resolve_symbols(resolved["sources"], resolved["active_paths"])
                self.assertEqual({name: item["symbol"] for name, item in found.items()}, expected)
                replacements, generated = binding.build_instrumentation(resolved, "/copied/app.asar")
                self.assertEqual(set(generated), {
                    "preview-test-bindings.mjs", "pr-watch-test-bindings.mjs", "antigravity-test-bindings.mjs",
                })
                for path, source in replacements.items():
                    self.assertTrue(source.startswith(resolved["sources"][path].encode()))
                self.assertNotIn("unused-old-chunk", "".join(generated.values()))
                for name, item in found.items():
                    self.assertIn(
                        f'export {{{expected[name]} as {item["export"]}}};',
                        replacements[item["path"]].decode(),
                    )
                routing = replacements[resolved["runtime"]].decode()
                self.assertIn(f'from "./dependencies-{generation}.mjs";', routing)
                self.assertIn("__t3FlatpakTest_policyGen(function*", routing)
                self.assertIn("if (noticeKind === 'pull-request-watch') dispatchMode = 'goal';", routing)

    def test_duplicate_live_definition_fails_closed(self):
        resolved, _ = self.fixture(80)
        path = "apps/server/dist/duplicate.mjs"
        resolved["sources"][path] = "// " + binding.EFFECT + "\nconst runPromise$900 = null;\n"
        resolved["active_paths"] = resolved["active_paths"] | {path}
        with self.assertRaisesRegex(ValueError, "exactly one live.*runPromise; found 2"):
            binding.build_instrumentation(resolved, "/copied/app.asar")

    def test_quoted_declaration_lookalikes_are_ignored(self):
        resolved, expected = self.fixture(80)
        path = resolved["server"]
        marker = "// ../../" + binding.EFFECT + "\n"
        resolved["sources"][path] = resolved["sources"][path].replace(
            marker, marker + "const example = `\nconst runPromise$999 = null;\n`;\n"
        )
        found = binding.resolve_symbols(resolved["sources"], resolved["active_paths"])
        self.assertEqual(found["runPromise"]["symbol"], expected["runPromise"])

    def test_matching_name_in_wrong_original_module_is_rejected(self):
        resolved, _ = self.fixture(80)
        path = resolved["server"]
        resolved["sources"][path] = resolved["sources"][path].replace(
            "// ../../" + binding.EFFECT + "\n", "// ../../node_modules/unrelated/Effect.js\n"
        )
        with self.assertRaisesRegex(ValueError, "exactly one live.*runPromise; found 0"):
            binding.build_instrumentation(resolved, "/copied/app.asar")

    def test_ambiguous_policy_and_second_instrumentation_are_rejected(self):
        resolved, _ = self.fixture(80)
        replacements, _ = binding.build_instrumentation(resolved, "/copied/app.asar")
        resolved["sources"].update({path: source.decode() for path, source in replacements.items()})
        with self.assertRaisesRegex(ValueError, "already instrumented"):
            binding.build_instrumentation(resolved, "/copied/app.asar")
        resolved, _ = self.fixture(81)
        resolved["sources"][resolved["runtime"]] *= 2
        with self.assertRaisesRegex(ValueError, "exactly one notification routing block"):
            binding.build_instrumentation(resolved, "/copied/app.asar")

    def minified_fixture(self, generation=15):
        base = "apps/server/dist/"
        entry = base + "bin.mjs"
        runtime = base + f"runtimeLayer-{generation}.mjs"
        dependencies = base + f"Schema-{generation}.mjs"
        node_wrapper = base + f"NodeServices-wrap-{generation}.mjs"
        node_impl = base + f"NodeServices-impl-{generation}.mjs"
        server = base + f"server-{generation}.mjs"

        deps_source = (
            f"var c_=/* @__PURE__ */ e({{isEffect:()=>u_,runPromise:()=>Nv{generation},"
            f"provide:()=>h0{generation},provideService:()=>C0{generation},gen:()=>P_{generation},"
            f"succeed:()=>q{generation},fail:()=>J{generation},sync:()=>T_{generation},"
            f"scoped:()=>E0{generation},map:()=>t1{generation},catch:()=>c1{generation}}});\n"
            f"var Yt=/* @__PURE__ */ e({{isOption:()=>Xt,none:()=>none{generation},some:()=>A{generation}}});\n"
            f"const mergeAll=(...e)=>fromBuildMemo(e);\n"
            f"var Digest=class extends (/*#__PURE__*/ Sv()(`effect/crypto/Digest`)){{}};"
            f"const _4{generation}=/*#__PURE__*/ ef(Digest,{{}});\n"
            f"var SecureRandom=class extends (/*#__PURE__*/ Sv()(`effect/crypto/SecureRandom`)){{}};"
            f"const Wy{generation}=/*#__PURE__*/ ef(SecureRandom,{{}});\n"
            f"var ChildProcessSpawner=class extends (/*#__PURE__*/ t()(`effect/process/ChildProcessSpawner`)){{}};\n"
            f"function cliArchiveTarCommand(e,t){{return e}}\n"
            f"var ProjectionStoreV2=class extends ze()(`t3/orchestration-v2/ProjectionStore/ProjectionStoreV2`){{}};\n"
            f"var PullRequestService=class extends E()(`t3/pullRequest/PullRequestService`){{}};\n"
        )
        server_source = (
            f"var ServerBrowserContexts=class{{}};\n"
            f"const u8e{generation}=L(`headlessChrome.captureHtmlScreenshot`)(function*(e){{}});\n"
            f"const d8e{generation}=L(`headlessChrome.measureHtmlHeights`)(function*(e){{}});\n"
            f"const setInputFiles=async(e,t)=>{{}};\n"
            f"const Xw{generation}=z(function*(){{}}),Zw=ku(PullRequestWatchReactor,Xw{generation});\n"
            f"const rA{generation}=L(`prepareAntigravityProfile`)(function*(e){{}});\n"
            f"function buildAntigravityAcpSpawnInput(e){{return e}}\n"
            f"const Yk{generation}=L(`resolveAntigravityInstanceDirectories`)(function*(e,t){{}});\n"
            f"function antigravityAuthConfigIssue(e){{return null}}\n"
            f"function isAntigravitySignInRequiredError(e){{return!1}}\n"
            f"const bM{generation}=L(`makeAntigravityAcpRuntime`)(function*(e){{}});\n"
        )
        runtime_source = (
            f'import"./Schema-{generation}.mjs";'
            f'import"./NodeServices-wrap-{generation}.mjs";'
            f'import"./server-{generation}.mjs";\n'
            f"var OrchestratorV2=class extends Hc()(`t3/orchestration-v2/Orchestrator/OrchestratorV2`){{}};\n"
            "function dispatch(r){"
            "let de=r.notification?.source.kind,"
            "fe=r.creationSource===`server`&&(de===`command`||r.notification?.source.kind===`monitor`&&r.notification.source.pullRequest!==void 0);"
            "if(!ee&&r.steerFollowUpOfRunId===void 0&&!_s(r)&&(ue===void 0?de===`delegated_task`||fe:ue.taskIds.every(e=>d.subagents.find(t=>t.id===e)?.completionWake===`always`))){"
            "let e=d.runs.find(e=>e.status===`running`),n=e?.activeAttemptId,t=e?d.providerThreads.find(t=>t.id===e.providerThreadId):void 0,i=n?d.providerTurns.find(e=>e.runAttemptId===n&&e.status===`running`):void 0;"
            "if(e!==void 0&&n!==void 0&&t?.providerSessionId!=null&&(!fe||t.goal?.status===`active`)&&(i===void 0||!S_(i))){"
            "let n=yield*_.get(t.providerSessionId).pipe(H(()=>rl()));"
            "ec(n)&&!(yield*stopReachedRun(r,r.threadId,e.id))&&(E={type:`steer_active`,targetRunId:e.id})}}"
            "let pe=r.manualContinuationOfRunId===void 0?null:r.notification;}"
        )
        modules = {
            entry: f"import(`./runtimeLayer-{generation}.mjs`);\n",
            runtime: runtime_source,
            dependencies: deps_source,
            node_wrapper: f'export{{t as layer}}from"./NodeServices-impl-{generation}.mjs";\n',
            node_impl: f"const lt{generation}=1;export{{lt{generation} as t}};\n",
            server: server_source,
            base + "unused-old-chunk.mjs": deps_source + server_source,
        }
        patch = binding.load_patcher()
        return {
            "sources": modules,
            "active_paths": patch.active_module_paths(modules),
            "runtime": runtime,
            "server": server,
        }

    def test_v018_agent_pull_request_ends_is_bound_only_when_present(self):
        resolved = self.minified_fixture(17)
        _, generated = binding.build_instrumentation(resolved, "/copied/app.asar")
        self.assertNotIn("AgentPullRequestEnds", generated["pr-watch-test-bindings.mjs"])

        resolved = self.minified_fixture(18)
        resolved["sources"][resolved["runtime"]] += (
            "var AgentPullRequestEnds=class extends lc()(`t3/orchestration-v2/AgentPullRequestEnds`){};\n"
        )
        replacements, generated = binding.build_instrumentation(resolved, "/copied/app.asar")
        self.assertIn("AgentPullRequestEnds: AgentPullRequestEnds", generated["pr-watch-test-bindings.mjs"])
        self.assertIn(
            f"export {{AgentPullRequestEnds as {binding.PREFIX}AgentPullRequestEnds}};",
            replacements[resolved["runtime"]].decode(),
        )

        resolved = self.minified_fixture(19)
        resolved["sources"][resolved["runtime"]] += (
            "var AgentPullRequestEnds=class extends lc()(`t3/orchestration-v2/AgentPullRequestEnds`){};\n" * 2
        )
        with self.assertRaisesRegex(ValueError, "AgentPullRequestEnds; found 2"):
            binding.build_instrumentation(resolved, "/copied/app.asar")

    def test_v018_measure_html_render_binds_as_measure_html_heights(self):
        resolved = self.minified_fixture(18)
        server = resolved["server"]
        source = resolved["sources"][server]
        self.assertEqual(source.count("`headlessChrome.measureHtmlHeights`"), 1)
        resolved["sources"][server] = source.replace(
            "`headlessChrome.measureHtmlHeights`", "`headlessChrome.measureHtmlRender`"
        )
        found = binding.resolve_symbols(resolved["sources"], resolved["active_paths"])
        self.assertEqual(found["measureHtmlHeights"], {
            "path": server, "symbol": "d8e18", "export": binding.PREFIX + "measureHtmlHeights",
        })

    def test_minified_chunks_without_section_comments_generate_portable_imports(self):
        resolved = self.minified_fixture(15)
        found = binding.resolve_symbols(resolved["sources"], resolved["active_paths"])
        self.assertEqual(found["runPromise"]["symbol"], "Nv15")
        self.assertEqual(found["catch_"]["symbol"], "c115")
        self.assertEqual(found["some"]["symbol"], "A15")
        self.assertEqual(found["none"]["symbol"], "none15")
        self.assertEqual(found["nodeServices"]["path"], "apps/server/dist/NodeServices-impl-15.mjs")
        self.assertEqual(found["nodeServices"]["symbol"], "lt15")
        self.assertEqual(found["digestServices"]["symbol"], "_415")
        self.assertEqual(found["randomServices"]["symbol"], "Wy15")
        self.assertEqual(found["reactorMake"]["symbol"], "Xw15")
        self.assertEqual(found["captureHtmlScreenshot"]["symbol"], "u8e15")
        self.assertEqual(found["prepareAntigravityProfile"]["symbol"], "rA15")

        replacements, generated = binding.build_instrumentation(resolved, "/copied/app.asar")
        self.assertEqual(set(generated), {
            "preview-test-bindings.mjs", "pr-watch-test-bindings.mjs", "antigravity-test-bindings.mjs",
        })
        self.assertNotIn("unused-old-chunk", "".join(generated.values()))
        self.assertIn("export const prWatchDeliveryUsesPullRequest = true;", generated["pr-watch-test-bindings.mjs"])
        routing = replacements[resolved["runtime"]].decode()
        self.assertIn(
            "const {command: r, projection: d, providerSessions: _, "
            "stopReachedRun: stopReachedRun, freshContext: ee, delegatedCompletion: ue} = input;",
            routing,
        )
        self.assertIn("let E = input.dispatchMode;", routing)
        self.assertIn("return E;", routing)

    def test_minified_duplicate_or_missing_contract_fails_closed(self):
        resolved = self.minified_fixture(16)
        extra = "apps/server/dist/dup.mjs"
        resolved["sources"][extra] = (
            "var Digest=class extends (/*#__PURE__*/ Service()(`effect/crypto/Digest`)){};"
            "const _4dup=/*#__PURE__*/ effect(Digest,{});\n"
        )
        resolved["active_paths"] = resolved["active_paths"] | {extra}
        with self.assertRaisesRegex(ValueError, "exactly one live.*digest.js"):
            binding.build_instrumentation(resolved, "/copied/app.asar")

        resolved = self.minified_fixture(17)
        dispatch_idx = resolved["sources"][resolved["runtime"]].index("function dispatch(")
        resolved["sources"][resolved["runtime"]] += resolved["sources"][resolved["runtime"]][dispatch_idx:]
        with self.assertRaisesRegex(ValueError, "exactly one notification routing block"):
            binding.build_instrumentation(resolved, "/copied/app.asar")


if __name__ == "__main__":
    unittest.main()
