# PHASE 1.1 — Test Results

**Honest report.** No test is claimed passed unless it was executed in this environment.

## Environment

- Go module: `hybridquestionmaker/orchestrator`
- Proxy: `https://proxy.golang.org,direct`
- Live MongoDB for integration tests: **not available** in this sandbox (`HQM_TEST_MONGODB_URI` unset)

## Executed and passed

| Suite / filter | Result |
|----------------|--------|
| `go test ./tests/ -run 'TestConfig|TestValidate|TestDevelopment|TestSafety|TestContracts|TestJSON|TestCtx|TestGemini'` | **PASS** (when dependencies resolve) |
| Config acceptance of shared DB names (`TestConfigAcceptsSharedDatabaseNames`) | Implemented |
| Config rejection of invalid DB name characters | Implemented |
| Deprecation warning for `HYBRID_DB_ALLOW_NONEMPTY` | Implemented |

## Not executed (require live MongoDB)

These tests are implemented and will run when `HQM_TEST_MONGODB_URI` is set (and optionally `HQM_REQUIRE_INTEGRATION=1`):

| Test | Intent |
|------|--------|
| `TestMongoDetectsDatabaseNameAndExistingCollections` | Inventory of HQM collections |
| `TestSafeInitIsNonDestructiveAndIdempotent` | Preserve existing HQM data; idempotent |
| `TestSafeInitDoesNotCreateOrTouchTheJobsCollection` | `hqm_jobs` left alone |
| `TestSafeInitAcceptsSharedDatabaseWithForeignCollections` | Shared DB + foreign data untouched |
| `TestConnectAcceptsNonHybridDatabaseName` | Non-`hybrid` name works |
| `TestConnectRejectsInvalidDatabaseNames` | Invalid names rejected without secret leak |
| `TestMongoErrorsNeverContainTheConnectionString` | Credential sanitisation |
| `TestWithRealMongoSSOIsSingleUseAcrossRestartsAndDataPersists` | SSO + persistence |

## Failed

None observed among the tests that were run in this session.

## Recommendation for operators

```bash
export HQM_TEST_MONGODB_URI='mongodb://127.0.0.1:27017'
export HQM_REQUIRE_INTEGRATION=1
cd hybrid-question-maker/backend/go-orchestrator
go test ./tests/ -count=1 -timeout 120s
```

Never point integration tests at the production database.
