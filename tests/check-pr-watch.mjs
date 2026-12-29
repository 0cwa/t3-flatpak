// Exercise the shipped reactor with deterministic API responses, not a live PR.
import assert from "node:assert/strict";
import { t, runPromise, prWatchDeliveryTest, prWatchDeliveryUsesPullRequest, option } from "./pr-watch-test-bindings.mjs";

const now = new Date().toISOString();
const initialWatch = () => ({
  startedAt: now, headSha: "abc123", failedChecks: [], passed: false,
  passedChecks: [], conflicting: false, remarksThrough: now,
  remarkIds: [], wakes: 0, checksAwaitedSince: null,
});

await runPromise(t.gen(function* () {
  let watch = initialWatch();
  let status = "pending";
  let optionalChecks = [];
  let commentsFail = false;
  let detailFails = false;
  let hasComment = false;
  let uuid = 0;
  const wakes = [];
  const commands = [];
  const engine = { dispatch: command => t.sync(() => {
    commands.push(command);
    watch = command.watch;
    if (command.wake) wakes.push(command.wake);
  }) };
  const projections = { getThreadsWithPullRequests: () => t.succeed([{
    id: "test-thread", projectId: "test-project", settledAt: null,
    settledOverride: null, archivedAt: null,
    lineage: { relationshipToParent: null },
    pullRequests: [{ host: "github.com", repository: "test/repo", number: 1,
      url: "https://github.com/test/repo/pull/1", source: "agent", snapshot: null, watch }],
  }]) };
  const comment = { id: "new-comment", kind: "comment", author: { login: "reviewer" },
    body: "Review completed", createdAt: new Date(Date.parse(now) + 1).toISOString(),
    editedAt: null, path: null, reviewState: null, url: null };
  const pullRequests = {
    // Like GitHub, the fingerprint changes when any check does, required or not.
    watchFingerprint: () => t.succeed({ status: [status, ...optionalChecks.map(check => check.status)].join(" "), remarks: hasComment ? "new-comment" : "unchanged" }),
    invalidate: () => t.succeed(undefined),
    // T3 0.1.17 wraps each sweep and asks whether the host has a separate checks poll.
    withSharedProjectReads: effect => effect,
    pollsChecks: () => false,
    detail: () => detailFails ? t.fail(new Error("Check endpoint unavailable")) : t.succeed({
      state: "open", headSha: "abc123", baseBranch: "main", mergeability: "mergeable",
      viewer: "viewer", author: { login: "author" }, capabilities: { checksAlwaysReport: true },
      checks: [{ name: "build", status, required: true,
        url: "https://github.com/test/repo/actions/runs/1" }, ...optionalChecks],
    }),
    activity: () => commentsFail ? t.fail(new Error("Comment endpoint unavailable")) : t.succeed({
      comments: hasComment ? [comment] : [], reviewThreads: [],
      commentsTruncated: false, reviewThreadsTruncated: false,
    }),
  };
  const make = () => t.make.pipe(
    t.provideService(t.OrchestratorV2, engine), t.provideService(t.ProjectionStoreV2, projections),
    t.provideService(t.PullRequestService, pullRequests),
    t.provideService(t.SecureRandom, { uuidV4: () => t.succeed(`test-${++uuid}`) }),
    // From v0.1.18 the reactor reads merge and close commands agents ran.
    ...(t.AgentPullRequestEnds ? [t.provideService(t.AgentPullRequestEnds, { byThread: new Map() })] : []),
  );
  let reactor = yield* make();
  yield* reactor.sweep;
  assert.equal(wakes.length, 0);

  status = "success";
  hasComment = true;
  commentsFail = true;
  yield* reactor.sweep;
  assert.equal(wakes.length, 1, "Successful required checks must wake despite a failed comment read");
  assert.match(wakes[0].text, /required check passed/);
  assert.equal(watch.remarksThrough, now, "Unavailable comments must not advance their cursor");

  // More than the eight-read give-up threshold must keep a readable PR watched.
  for (let i = 0; i < 9; i++) yield* reactor.sweep;
  assert(watch, "Comment failures must not end a watch with readable check data");
  assert.equal(wakes.length, 1, "Retries must not repeat the successful check notification");

  // Reconstructing the reactor models restart: persisted watch state deduplicates.
  reactor = yield* make();
  yield* reactor.sweep;
  assert.equal(wakes.length, 1);
  commentsFail = false;
  yield* reactor.sweep;
  assert.equal(wakes.length, 2, "Recovered comments must still be delivered");
  assert.match(wakes[1].text, /Review completed/);
  assert.equal(watch.remarksThrough, comment.createdAt);
  yield* reactor.sweep;
  assert.equal(wakes.length, 2, "Recovered comments must be delivered once");

  status = "pending";
  yield* reactor.sweep;
  status = "failure";
  commentsFail = true;
  // Force an activity read while a failed check becomes visible.
  reactor = yield* make();
  yield* reactor.sweep;
  assert.equal(wakes.length, 3);
  assert.match(wakes[2].text, /Checks failed/);

  detailFails = true;
  const before = commands.length;
  yield* reactor.sweep;
  assert.equal(commands.length, before, "Failed detail reads must not invent check updates");
  assert.equal(wakes.length, 3);
  // PR #163: an already-reported optional failure must not mask completion.
  detailFails = false;
  commentsFail = false;
  hasComment = false;
  watch = initialWatch();
  wakes.length = 0;
  status = "success";
  optionalChecks = [
    { name: "Debug APK", status: "failure", required: false, url: null },
    { name: "Unit tests", status: "pending", required: false, url: null },
    { name: "Production build", status: "pending", required: false, url: null },
  ];
  reactor = yield* make();
  yield* reactor.sweep;
  assert.equal(wakes.length, 1);
  optionalChecks[1].status = "success";
  yield* reactor.sweep;
  assert.equal(wakes.length, 1);
  optionalChecks[2].status = "success";
  yield* reactor.sweep;
  assert.equal(wakes.length, 2, "Completion must wake even with an earlier optional failure");
  assert.match(wakes[1].text, /Remaining checks finished/);
  assert.match(wakes[1].text, /Unit tests: success/);
  assert.match(wakes[1].text, /Debug APK: failure/);
  yield* reactor.sweep;
  reactor = yield* make();
  yield* reactor.sweep;
  assert.equal(wakes.length, 2, "Completion is reported once across restart");

  // Jobs behind `needs:` appear only once an earlier job has finished.
  const optional = (name, checkStatus) => ({ name, status: checkStatus, required: false, url: null });
  for (const gap of [false, true]) {
    watch = initialWatch();
    wakes.length = 0;
    optionalChecks = [optional("Debug APK", "pending")];
    reactor = yield* make();
    yield* reactor.sweep;
    assert.equal(wakes.length, 1);
    optionalChecks = [optional("Debug APK", "success")];
    if (gap) {
      yield* reactor.sweep;
      assert.equal(wakes.length, 2, "Everything listed so far has finished");
    }
    const before = wakes.length;
    optionalChecks.push(optional("Emulator UI", "pending"));
    yield* reactor.sweep;
    assert.equal(wakes.length, before, "A pending late job must not be reported as finished");
    optionalChecks[1].status = "success";
    yield* reactor.sweep;
    assert.equal(wakes.length, before + 1, "A late job must wake when it finishes");
    assert.match(wakes[before].text, /Emulator UI: success/);
    yield* reactor.sweep;
    assert.equal(wakes.length, before + 1, "A late job is reported once");
  }

  const replay = function* (steps, overrides = {}) {
    watch = { ...initialWatch(), ...overrides };
    wakes.length = 0;
    const counts = [];
    for (const [required, ...optionals] of steps) {
      status = required;
      optionalChecks = optionals;
      reactor = yield* make();
      yield* reactor.sweep;
      counts.push(wakes.length);
    }
    return counts;
  };
  // From v0.1.18 an approval hold defers the remaining-checks wake.
  if (t.AgentPullRequestEnds) {
    const run = "https://github.com/test/repo/actions/runs/2";
    const workflow = { name: "Release", status: "action-required", url: run,
      description: "A maintainer must approve this workflow before it can run." };
    const job = { ...optional("Deploy", "action-required"), url: `${run}/job/3` };
    const cleared = { ...job, status: "success" };
    // A pending Actions job or a missing URL would keep the workflow hold open.
    const pending = { ...optional("Lint", "pending"), url: "https://ci.example.com/lint" };
    const done = { ...pending, status: "success" };
    for (const held of [job, workflow]) {
      for (const lintFinishesFirst of [true, false]) {
        assert.deepEqual(yield* replay([
          ["success"],
          ["success", held],
          ["success", held, pending],
          lintFinishesFirst ? ["success", held, done] : ["success", cleared, pending],
          ["success", cleared, done],
          ["success", cleared, done],
        ]), [1, 2, 2, 2, 3, 3], `Wait for ${held.name} approval and Lint, then wake once`);
        assert.match(wakes[2].text, /Remaining checks finished/);
        assert.match(wakes[2].text, /Lint: success/);
      }
    }
    for (const gate of ["pending", "failure"]) {
      yield* replay([["success"], ["success", workflow], [gate, workflow, pending]]);
      assert(!watch.owedChecks.includes("Lint"), `Do not track Lint while build is ${gate}`);
    }
  }
  assert.deepEqual(yield* replay([
    ["success", optional("Lint", "pending")],
    ["failure", optional("Lint", "pending")],
    ["failure", optional("Lint", "success")],
    ["failure", optional("Lint", "success")],
  ]), [1, 2, 3, 3], "A finished failure is reported once");
  assert.deepEqual(yield* replay([
    ["success", optional("Lint", "pending"), optional("Removed", "pending")],
    ["success", optional("Lint", "pending")],
    ["success", optional("Lint", "success")],
  ]), [1, 1, 2], "A check that disappears must not block completion");
  assert.deepEqual(yield* replay([
    ["pending", { ...optional("More checks", "pending"), placeholder: true }],
    ["success"],
  ], { awaitingBaseline: "all" }), [0, 1], "Checks passing during the first full read must wake");

}));
const queued = { type: "queue_after_active" };
const defaultPullRequest = { host: "github.com", repository: "test/repo", number: 1 };
async function route(overrides = {}) {
  const { goalStatus = "active", active = true, runningTurn = true,
    supportsActiveSteering = true, interruptsTools = false, stopped = false,
    noticeKind = "monitor", source = "server", messageId = "message:pr-watch:test",
    pullRequest = noticeKind === "monitor" ? defaultPullRequest : undefined,
    freshContext = false } = overrides;
  const activeRun = { id: "active-run", status: "running", providerThreadId: "provider-thread",
    activeAttemptId: "attempt", userMessageId: "active-message" };
  return runPromise(prWatchDeliveryTest({
    command: { threadId: "test-thread", messageId, createdBy: "agent", creationSource: source,
      text: "", attachments: [],
      notification: { source: { kind: noticeKind, ...(pullRequest != null ? { pullRequest } : {}) } } },
    projection: { runs: active ? [activeRun] : [],
      providerThreads: [{ id: "provider-thread", providerSessionId: "session", goal: { status: goalStatus } }],
      providerTurns: runningTurn ? [{ runAttemptId: "attempt", status: "running" }] : [],
      messages: [], subagents: [] },
    providerSessions: { get: () => t.succeed(option.some({ providerSession: { capabilities: {
      turns: { supportsActiveSteering, activeSteeringInterruptsTools: interruptsTools },
    } } })) },
    stopReachedRun: () => t.succeed(stopped),
    dispatchMode: queued, freshContext,
  }));
}

assert.deepEqual(await route(), { type: "steer_active", targetRunId: "active-run" },
  "A PR-watch update must reach an active goal instead of waiting behind that goal forever");
const monitorGuardCase = prWatchDeliveryUsesPullRequest
  ? { pullRequest: null }
  : { messageId: "message:other-monitor" };
for (const settings of [
  { goalStatus: "complete" }, { active: false }, { runningTurn: false },
  { supportsActiveSteering: false }, { interruptsTools: true }, { stopped: true },
  { freshContext: true }, { source: "provider" }, monitorGuardCase,
]) assert.deepEqual(await route(settings), queued, JSON.stringify(settings));
assert.equal((await route({ noticeKind: "command", messageId: "command-complete" })).type, "steer_active");
assert.deepEqual(await route({ noticeKind: "command", goalStatus: "complete" }), queued);
assert.equal((await route({ noticeKind: "delegated_task", goalStatus: "complete" })).type, "steer_active");
console.log("PR watch passed: outage retries/recovery/deduplication and safe delivery into active goals.");
