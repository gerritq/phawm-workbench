#!/bin/zsh
cd -- "${0:A:h}"
if command -v python3 >/dev/null 2>&1; then
  exec python3 server.py
fi
runtime_python="${HOME}/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
if [[ -x "$runtime_python" ]]; then
  exec "$runtime_python" server.py
fi
print "Python 3.9 or newer is required."
read
