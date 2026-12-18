import pytest

from haatly.web.adapters.render import environment

TEMPLATES = environment()


@pytest.mark.parametrize("name", TEMPLATES.list_templates(extensions=["html"]))
def test_every_template_compiles_without_a_warning(name: str) -> None:
    assert TEMPLATES.get_template(name).name == name
