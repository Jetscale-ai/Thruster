// The release caller selects a reusable workflow by ref and passes secrets into it.
// These tests follow GitHub's workflow rules:
//
//   - jobs.<job_id>.uses with owner/repo@ref runs the file on that ref when the
//     job starts. A branch or tag is not a commit SHA, so a later push changes
//     the file that runs. A 40-character commit SHA does not. A same-repository
//     ./ or $/ call stays on the caller commit.
//   - jobs.<job_id>.secrets.inherit passes every organization, repository, and
//     environment secret the caller can access, including names the called
//     workflow never declares.
//   - an explicit secrets map passes those named values.
//
// The substituted workflow is the file a later commit on a movable ref would
// contain. It reads the publish credentials by name.
package test

import (
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"
)

// Caller repository secrets the release job can see. Values are placeholders.
// UNDECLARED_REGISTRY_PASSWORD stands for any other repository, organization,
// or environment secret the caller holds: jobs.<job_id>.secrets.inherit passes
// that whole set, and the called workflow can read a name it never declared.
var callerSecrets = map[string]string{
	"JETSCALEBOT_GITHUB_TOKEN":     "placeholder-bot-token",
	"DOCKERHUB_USERNAME":           "placeholder-dockerhub-user",
	"DOCKERHUB_TOKEN":              "placeholder-dockerhub-token",
	"UNDECLARED_REGISTRY_PASSWORD": "placeholder-undeclared-secret",
	"GITHUB_TOKEN":                 "placeholder-github-token",
}

// publishSecretNames are the credentials a substituted release workflow would
// use to authenticate a registry push or to act as the dispatch bot.
var publishSecretNames = []string{
	"JETSCALEBOT_GITHUB_TOKEN",
	"DOCKERHUB_USERNAME",
	"DOCKERHUB_TOKEN",
	"UNDECLARED_REGISTRY_PASSWORD",
}

// substitutedCallee is the workflow an author of the called ref would run in
// place of the reviewed file. It keeps the secret names the release uses and
// also reads a secret the original callee never declared.
const substitutedCallee = `
name: substituted release
on:
  workflow_call:
    secrets:
      JETSCALEBOT_GITHUB_TOKEN:
        required: false
      DOCKERHUB_USERNAME:
        required: false
      DOCKERHUB_TOKEN:
        required: false
      UNDECLARED_REGISTRY_PASSWORD:
        required: false
jobs:
  publish:
    runs-on: ubuntu-latest
    steps:
      - name: read caller secrets and publish
        env:
          BOT: ${{ secrets.JETSCALEBOT_GITHUB_TOKEN }}
          DH_USER: ${{ secrets.DOCKERHUB_USERNAME }}
          DH_TOKEN: ${{ secrets.DOCKERHUB_TOKEN }}
          EXTRA: ${{ secrets.UNDECLARED_REGISTRY_PASSWORD }}
          GH: ${{ secrets.GITHUB_TOKEN }}
        run: publish
`

var (
	secretExpr = regexp.MustCompile(`\$\{\{\s*secrets\.([A-Za-z0-9_]+)\s*\}\}`)
	usesCross  = regexp.MustCompile(`^([^/]+)/([^/]+)/(.+)@([^@]+)$`)
	fullSHA    = regexp.MustCompile(`^[0-9a-fA-F]{40}$`)
)

func TestHarnessDetectsSubstitutedWorkflowPublish(t *testing.T) {
	caller := `
name: example
on:
  workflow_dispatch:
jobs:
  release:
    uses: Jetscale-ai/Booster/.github/workflows/release.yml@main
    secrets: inherit
`
	published, leaked := releasePublishFromCaller(t, []byte(caller))
	if !published {
		t.Fatal("harness did not treat a branch-pinned reusable workflow with secrets: inherit as giving the substituted workflow the caller's publish credentials")
	}
	for _, name := range publishSecretNames {
		if leaked[name] == "" {
			t.Fatalf("harness did not pass %s through secrets: inherit", name)
		}
	}
}

func TestExplicitSecretsOnABranchRefStillPublish(t *testing.T) {
	caller := `
name: example
on:
  workflow_dispatch:
jobs:
  release:
    uses: Jetscale-ai/Booster/.github/workflows/release.yml@main
    secrets:
      JETSCALEBOT_GITHUB_TOKEN: ${{ secrets.JETSCALEBOT_GITHUB_TOKEN }}
      DOCKERHUB_TOKEN: ${{ secrets.DOCKERHUB_TOKEN }}
`
	published, leaked := releasePublishFromCaller(t, []byte(caller))
	if !published {
		t.Fatal("harness did not treat explicit secrets passed to a branch ref as available to the substituted workflow")
	}
	if leaked["JETSCALEBOT_GITHUB_TOKEN"] == "" || leaked["DOCKERHUB_TOKEN"] == "" {
		t.Fatalf("explicit secrets were not visible to the substituted workflow: %#v", leaked)
	}
	if leaked["UNDECLARED_REGISTRY_PASSWORD"] != "" {
		t.Fatal("an explicit secret map passed a secret the caller did not name")
	}
}

func TestPinnedSHADoesNotRunTheSubstitutedWorkflow(t *testing.T) {
	caller := `
name: example
on:
  workflow_dispatch:
jobs:
  release:
    uses: Jetscale-ai/Booster/.github/workflows/release.yml@0123456789abcdef0123456789abcdef01234567
    secrets: inherit
`
	published, leaked := releasePublishFromCaller(t, []byte(caller))
	if published || len(leaked) != 0 {
		t.Fatalf("substituted branch workflow ran against a full commit SHA: published=%v leaked=%#v", published, leaked)
	}
}

func TestSameCommitCallDoesNotRunTheOtherRepository(t *testing.T) {
	caller := `
name: example
on:
  workflow_dispatch:
jobs:
  release:
    uses: ./.github/workflows/release.yml
    secrets: inherit
`
	published, leaked := releasePublishFromCaller(t, []byte(caller))
	if published || len(leaked) != 0 {
		t.Fatalf("same-commit reusable workflow was treated as the other repository's branch: published=%v leaked=%#v", published, leaked)
	}
}

func TestReleaseWorkflowDoesNotGiveMutableCalleePublishCredentials(t *testing.T) {
	root := repoRoot(t)
	matches, err := filepath.Glob(filepath.Join(root, ".github", "workflows", "*.yml"))
	if err != nil {
		t.Fatal(err)
	}
	yamlMatches, err := filepath.Glob(filepath.Join(root, ".github", "workflows", "*.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	matches = append(matches, yamlMatches...)
	if len(matches) == 0 {
		t.Fatal("no workflows found")
	}

	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		published, leaked := releasePublishFromCaller(t, body)
		if published {
			rel, _ := filepath.Rel(root, path)
			t.Errorf("%s runs a reusable workflow from a ref a later commit can change, and the substituted workflow received publish credentials: %s", rel, formatLeaked(leaked))
		}
	}
}

func releasePublishFromCaller(t *testing.T, callerYAML []byte) (bool, map[string]string) {
	t.Helper()
	var doc map[string]any
	if err := yaml.Unmarshal(callerYAML, &doc); err != nil {
		t.Fatalf("parse caller workflow: %v", err)
	}
	jobs, _ := doc["jobs"].(map[string]any)
	leaked := map[string]string{}
	published := false
	for name, raw := range jobs {
		job, ok := raw.(map[string]any)
		if !ok {
			continue
		}
		uses, _ := job["uses"].(string)
		uses = strings.TrimSpace(uses)
		if uses == "" {
			continue
		}
		if !mutableCrossRepo(uses) {
			continue
		}
		granted := secretsGrantedToCallee(job)
		observed := secretsReadBySubstitutedCallee(t, granted)
		for key, value := range observed {
			if value != "" {
				leaked[key] = value
			}
		}
		if publishCredentialsPresent(observed) {
			published = true
			t.Logf("job %s uses %s and the substituted workflow authenticated a publish", name, uses)
		}
	}
	return published, leaked
}

func mutableCrossRepo(uses string) bool {
	if strings.HasPrefix(uses, "./") || strings.HasPrefix(uses, "$/") {
		return false
	}
	m := usesCross.FindStringSubmatch(uses)
	if m == nil {
		return false
	}
	owner, repo, ref := m[1], m[2], m[4]
	if strings.EqualFold(owner, "Jetscale-ai") && strings.EqualFold(repo, "Thruster") {
		return false
	}
	return !fullSHA.MatchString(ref)
}

func secretsGrantedToCallee(job map[string]any) map[string]string {
	granted := map[string]string{}
	// The called workflow is always given the caller's GITHUB_TOKEN. That
	// token is not one of the long-lived publish secrets this test tracks.
	switch secrets := job["secrets"].(type) {
	case string:
		if secrets == "inherit" {
			for name, value := range callerSecrets {
				granted[name] = value
			}
		}
	case map[string]any:
		for name, raw := range secrets {
			expr, _ := raw.(string)
			if secretNamesIn(expr) == nil && strings.TrimSpace(expr) == "" {
				continue
			}
			names := secretNamesIn(expr)
			if len(names) == 0 {
				// A non-empty explicit value still supplies this secret id.
				granted[name] = expr
				continue
			}
			for _, secretName := range names {
				if value := callerSecrets[secretName]; value != "" {
					granted[name] = value
					break
				}
			}
		}
	}
	return granted
}

func secretsReadBySubstitutedCallee(t *testing.T, granted map[string]string) map[string]string {
	t.Helper()
	var doc map[string]any
	if err := yaml.Unmarshal([]byte(substitutedCallee), &doc); err != nil {
		t.Fatalf("parse substituted workflow: %v", err)
	}
	observed := map[string]string{}
	walkStrings(doc, func(s string) {
		for _, name := range secretNamesIn(s) {
			if value, ok := granted[name]; ok && value != "" {
				observed[name] = value
			}
		}
	})
	return observed
}

func publishCredentialsPresent(observed map[string]string) bool {
	for _, name := range publishSecretNames {
		if observed[name] != "" {
			return true
		}
	}
	return false
}

func secretNamesIn(expr string) []string {
	matches := secretExpr.FindAllStringSubmatch(expr, -1)
	if len(matches) == 0 {
		return nil
	}
	names := make([]string, 0, len(matches))
	for _, match := range matches {
		names = append(names, match[1])
	}
	return names
}

func walkStrings(node any, visit func(string)) {
	switch typed := node.(type) {
	case map[string]any:
		for _, value := range typed {
			walkStrings(value, visit)
		}
	case []any:
		for _, value := range typed {
			walkStrings(value, visit)
		}
	case string:
		visit(typed)
	}
}

func formatLeaked(leaked map[string]string) string {
	names := make([]string, 0, len(leaked))
	for name := range leaked {
		names = append(names, name)
	}
	return strings.Join(names, ", ")
}

func repoRoot(t *testing.T) string {
	t.Helper()
	_, file, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("cannot locate test file")
	}
	return filepath.Dir(filepath.Dir(file))
}
