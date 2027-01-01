from importlinter.cli import lint_imports


def test_layers_only_import_downwards():
    assert lint_imports() == 0
