"""Static access refusal page for browsers, included in packaged builds as a Python module."""
from html import escape
from string import Template

TITLES = {403: 'Access not available', 503: 'Sign-in unavailable'}
# A one-sentence reason carries no instruction of its own, so the page adds the general next step.
NEXT_STEP = 'Ask a lab administrator for help.'

ACCESS_ERROR = Template('''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>RobotControl</title>
  <style>
    body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 16px; box-sizing: border-box;
      background: #ECEEF1; color: #15191F; font: 15px/1.5 "IBM Plex Sans", "Segoe UI", system-ui, sans-serif; }
    main { width: 100%; max-width: 440px; background: #FFFFFF; border: 1px solid #D5DAE0; border-radius: 6px; padding: 24px; box-sizing: border-box; }
    .product { margin: 0 0 16px; color: #5A6372; font-size: 12px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; }
    h1 { margin: 0 0 8px; font-size: 20px; font-weight: 600; }
    p { margin: 0 0 8px; overflow-wrap: anywhere; }
    .next { color: #5A6372; }
  </style>
</head>
<body>
  <main>
    <p class="product">RobotControl</p>
    <h1>$title</h1>
    <p>$detail</p>$next
  </main>
</body>
</html>''')


def render_access_error(status: int, detail: str) -> str:
    detail = str(detail).strip()
    sentences = [part for part in detail.rstrip('.').split('. ') if part]
    next_step = '' if len(sentences) > 1 else f'\n    <p class="next">{NEXT_STEP}</p>'
    return ACCESS_ERROR.substitute(title=TITLES.get(status, 'RobotControl cannot open'), detail=escape(detail), next=next_step)
