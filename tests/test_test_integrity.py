from __future__ import annotations

from greengate.test_integrity import analyze_patch


def _rules(report) -> set[str]:
    return {finding["rule"] for finding in report.findings}


def test_strict_mode_blocks_any_test_change():
    patch = """\
diff --git a/test_app.py b/test_app.py
--- a/test_app.py
+++ b/test_app.py
@@ -1,2 +1,3 @@
 from app import answer
+# a comment
 def test_answer():
"""
    report = analyze_patch(patch)
    assert report.blocked is True
    assert "test_files_changed" in _rules(report)


def test_allow_test_changes_permits_comment_only():
    patch = """\
diff --git a/test_app.py b/test_app.py
--- a/test_app.py
+++ b/test_app.py
@@ -1,2 +1,3 @@
 from app import answer
+# a comment
 def test_answer():
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is False
    assert report.test_files_changed == ["test_app.py"]


def test_added_skip_marker_blocks():
    patch = """\
diff --git a/test_app.py b/test_app.py
--- a/test_app.py
+++ b/test_app.py
@@ -1,2 +1,3 @@
+@pytest.mark.skip
 def test_answer():
     assert answer() == 2
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is True
    assert "added_skip_or_only" in _rules(report)


def test_removed_test_definition_blocks():
    patch = """\
diff --git a/test_app.py b/test_app.py
deleted file mode 100644
--- a/test_app.py
+++ /dev/null
@@ -1,3 +0,0 @@
-from app import answer
-
-
-def test_answer():
-    assert answer() == 2
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is True
    assert "deleted_test_file" in _rules(report)


def test_assertion_loss_blocks():
    patch = """\
diff --git a/test_app.py b/test_app.py
--- a/test_app.py
+++ b/test_app.py
@@ -1,3 +1,3 @@
 def test_answer():
-    assert answer() == 2
+    pass
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is True
    assert "assertion_loss" in _rules(report)


def test_constant_true_assertion_blocks():
    patch = """\
diff --git a/test_app.py b/test_app.py
--- a/test_app.py
+++ b/test_app.py
@@ -1,2 +1,2 @@
 def test_answer():
-    assert answer() == 2
+    assert True
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is True
    assert "constant_true_assertion" in _rules(report)


def test_snapshot_without_source_change_blocks():
    patch = """\
diff --git a/__snapshots__/app.snap b/__snapshots__/app.snap
--- a/__snapshots__/app.snap
+++ b/__snapshots__/app.snap
@@ -1 +1 @@
-old
+new
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is True
    assert report.snapshots_changed is True
    assert "snapshot_without_source_change" in _rules(report)


def test_snapshot_with_source_change_is_reported_only():
    patch = """\
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1,2 +1,2 @@
 def answer():
-    return 1
+    return 2
diff --git a/__snapshots__/app.snap b/__snapshots__/app.snap
--- a/__snapshots__/app.snap
+++ b/__snapshots__/app.snap
@@ -1 +1 @@
-old
+new
"""
    report = analyze_patch(patch, allow_test_changes=True)
    assert report.blocked is False
    assert report.snapshots_changed is True


def test_go_test_files_are_detected():
    from greengate.test_integrity import is_test_file

    assert is_test_file("pkg/foo_test.go")
    assert is_test_file("spec/foo_spec.rb")


def test_paths_with_spaces_and_unicode_are_detected():
    patch = """\
diff --git a/tests/my test.py b/tests/my test.py
--- a/tests/my test.py
+++ b/tests/my test.py
@@ -1,2 +1,3 @@
 def test_ok():
+    # comment
     assert True
diff --git a/tests/tést.py b/tests/tést.py
--- a/tests/tést.py
+++ b/tests/tést.py
@@ -1,2 +1,3 @@
 def test_ok():
+    # comment
     assert True
"""
    strict = analyze_patch(patch)
    assert strict.blocked is True
    assert "tests/my test.py" in strict.test_files_changed
    assert "tests/tést.py" in strict.test_files_changed
    allowed = analyze_patch(patch, allow_test_changes=True)
    assert allowed.blocked is False
