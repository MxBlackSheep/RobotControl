"""Machine-token access to the local Run Control instance; never follows redirects."""
import http.client
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


PYHSL_INSTALL = Path(r'C:\PyHSL')


class PyHslError(Exception):
    """Invalid discovery, authentication, response or other request failure."""


class PyHslUnavailable(PyHslError):
    """Run Control is absent or its instance could not be verified."""


class PyHslUnverified(PyHslUnavailable):
    """Discovery, identity, token or transport could not be verified."""


class PyHslTimeout(PyHslError):
    """Run Control may still be processing the request."""


class PyHslRefusal(PyHslError):
    """Run Control refused the request (HTTP 409)."""


def configured_pyhsl_data_directory():
    """Return None for an absent install. Invalid install metadata raises."""
    override = os.environ.get('ROBOTCONTROL_PYHSL_DATA_DIR', '').strip()
    if override:
        return Path(override)
    try:
        raw = (PYHSL_INSTALL / 'current.json').read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    document = json.loads(raw)
    data = document.get('data') if isinstance(document, dict) else None
    if not isinstance(data, str) or not data.strip():
        raise ValueError('Missing PyHSL data folder')
    return Path(data)


def pyhsl_data_directory():
    try:
        directory = configured_pyhsl_data_directory()
    except (OSError, ValueError, RecursionError):
        directory = None
    return directory or PYHSL_INSTALL / 'data'


class PyHslClient:
    def __init__(self, data_dir=None, *, timeout=2):
        self.data_dir = data_dir
        self.timeout = timeout

    def _request(self, url, path, *, token='', method='GET', data=None, timeout=None,
                 max_bytes=None):
        # Windows loopback can take longer than the default read timeout to refuse.
        connection = http.client.HTTPConnection('127.0.0.1', url.port or 80, timeout=5)
        try:
            headers = {'Authorization': f'Bearer {token}'} if token else {}
            body = json.dumps(data) if data is not None else None
            if body is not None:
                headers['Content-Type'] = 'application/json'
            connection.connect()
            connection.sock.settimeout(timeout or self.timeout)
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            # Replace the token before decoding or exposing any server text.
            raw = response.read(max_bytes + 1) if max_bytes is not None else response.read()
            if max_bytes is not None and len(raw) > max_bytes:
                raise PyHslError('PyHSL response is too large')
            if response.length:
                raise PyHslUnverified('PyHSL response was interrupted')
            raw = raw.decode('utf-8')
            if token:
                raw = raw.replace(token, '[redacted]')
            if response.status == 409:
                try:
                    reason = json.loads(raw).get('error', 'PyHSL refused the request')
                except (ValueError, AttributeError):
                    reason = raw
                raise PyHslRefusal(str(reason))
            if response.status != 200:
                raise PyHslError(f'PyHSL returned HTTP {response.status}')
            return raw if max_bytes is not None else json.loads(raw)
        except TimeoutError:
            # It may be running and busy, so this is not the same as closed.
            raise PyHslTimeout('PyHSL did not answer in time') from None
        except ConnectionRefusedError:
            raise PyHslUnavailable('PyHSL is unreachable') from None
        except (OSError, http.client.HTTPException):
            raise PyHslUnverified('PyHSL response was interrupted') from None
        except (ValueError, UnicodeError):
            raise PyHslError('PyHSL returned an invalid response') from None
        finally:
            connection.close()

    def _discover(self):
        folder = Path(self.data_dir or pyhsl_data_directory()) / 'sessions' / 'app'
        try:
            instance = json.loads((folder / 'instance.json').read_text(encoding='utf-8'))
            # Only these discovery fields are accessed. Bootstrap is never used.
            url = urlsplit(instance['url'])
            instance_id = instance['instance_id']
            if (url.scheme != 'http' or url.hostname not in {'127.0.0.1', 'localhost'}
                    or url.username is not None or url.password is not None
                    or url.path not in {'', '/'} or url.query or url.fragment
                    or not isinstance(instance_id, str) or not instance_id or not (0 < (url.port or 80) <= 65535)):
                raise PyHslError('PyHSL discovery URL or identity is invalid')
        except FileNotFoundError:
            raise PyHslUnavailable('PyHSL discovery is unavailable') from None
        except TimeoutError:
            raise PyHslTimeout('PyHSL did not answer in time') from None
        except OSError:
            raise PyHslUnverified('PyHSL discovery could not be read') from None
        except (ValueError, KeyError, TypeError):
            raise PyHslError('PyHSL discovery is invalid') from None
        health = self._request(url, '/api/v1/health')
        if not isinstance(health, dict) or health.get('instance_id') != instance_id:
            raise PyHslUnverified('PyHSL instance does not match discovery')
        try:
            token = (folder / 'machine-token').read_text(encoding='utf-8').strip()
        except TimeoutError:
            raise PyHslTimeout('PyHSL did not answer in time') from None
        except OSError:
            raise PyHslUnverified('PyHSL machine token is unavailable') from None
        except UnicodeError:
            raise PyHslError('PyHSL machine token is invalid') from None
        if not token or not token.isascii() or any(c.isspace() for c in token):
            raise PyHslError('PyHSL machine token is invalid')
        return url, token

    def get(self, path, *, timeout=None):
        url, token = self._discover()
        return self._request(url, '/api/v1' + path, token=token, timeout=timeout)

    def post(self, path, data, *, timeout=60):
        """Validate or start through the machine API; the monitor only reads."""
        url, token = self._discover()
        return self._request(url, '/api/v1' + path, token=token, method='POST', data=data, timeout=timeout)

    def get_report(self, run_id, *, max_bytes):
        """Read bounded HTML through the same discovery and token handling."""
        url, token = self._discover()
        return self._request(url, f'/api/v1/runs/{run_id}/report', token=token, max_bytes=max_bytes)

    def get_monitor_script(self, *, max_bytes):
        """Read the public script after verifying the discovered instance."""
        url, _ = self._discover()
        return self._request(url, '/monitor.js', max_bytes=max_bytes)
