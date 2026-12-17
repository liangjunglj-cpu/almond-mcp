# Writing a tool's parameters

For people adding or changing an MCP tool in `almond_mcp/server.py` or `almond_mcp/environment_tools.py`.

AI apps read two things about a tool: its description (the docstring) and the JSON schema of its parameters. What a
parameter means belongs on the parameter. An AI then finds it next to the name it is filling in, and the compact mode and
the command line can show it without repeating the docstring.

```python
from typing import Annotated, Literal
from pydantic import Field
from almond_mcp.tool_params import EpwPath, one_of

@mcp.tool(annotations=READ_ONLY)
def shade_study(
    epw_path: EpwPath,
    study: Annotated[Literal["annual", "one_day"], Field(description="one_day: 21 June.")] = "annual",
    spacing_m: Annotated[float, Field(ge=0.1, le=20, description="Sensor spacing, m.")] = 0.6,
    shade: Annotated[str, one_of("Type of shade; default: none.", "louvre", "overhang")] = "",
) -> dict:
    """Hours of shade on a facade, per window. Use it before choosing a shade; needs no Rhino.
    Returns a table and a plan. Indicative: trees count as solid."""
```

## The parameter

- One or two short sentences: the unit, what leaving it out does (when the schema's default does not say it), and for an
  object or list its shape, with the keys named. Leave out what the name, the type or the listed values already say.
- Start with the fact that matters most: compact mode keeps only the first 70 characters for the tools it lists.
- If it matters in some calls only, begin with which: `Annual: ...`, `sg_bca: ...`, `Shoebox: ...`.
- A parameter that several tools share is named once in `almond_mcp/tool_params.py`. Do not bend one to fit a
  different meaning; write that one out.

## Fixed values

Read the code that checks the value first. A call that worked must keep working.

| The tool | Write |
| --- | --- |
| refuses every other value, in every call | `Literal["a", "b"]` |
| also takes `""`, another case or an alias, or checks the value only in some calls | `Annotated[str, one_of("...", "a", "b")]` |
| takes an open or very long list | `str`, with an example and the tool that lists them |

`one_of` puts the values in the schema, but the call still takes any text and the tool gives its own message. Never list
`""` as a value (some AI services refuse the whole tool); say in the description what leaving it out means.

`ge`, `gt`, `le` and `lt` are for limits the code already enforces in every call. When a limit applies only in some calls,
put the range in the description.

## The docstring

What the tool does, when to use it, what comes back, and what limits trust in it (BETA, estimates, not a certification).
No `Args:` section. The first sentence stands alone and stays within 160 characters, because menus and search results show
only that one. A colon followed by a capital letter ends it too. Long reference material goes in the docs.

## Checks

`tests/test_tool_parameters.py` fails for a parameter without a description. Tools from before this rule are on its
`NOT_YET_DONE` list: after converting one, delete its name there. For values listed from a constant, add a row to `ENUMS`, so
the two cannot drift apart. To see what an AI sees: `almond-mcp describe <tool>`.
