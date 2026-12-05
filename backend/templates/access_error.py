"""Static tunnel error template, included in packaged builds as a Python module."""
from string import Template

ACCESS_ERROR = Template('''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>RobotControl</title>
</head>
<body>
  <main><h1>RobotControl</h1><p>$detail</p></main>
</body>
</html>''')
