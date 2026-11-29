"""Machine-token access to the local Run Control instance; never follows redirects."""
import http.client
import json
import os
from pathlib import Path
import socket
import time
from urllib.parse import urlsplit


class PyHslError(Exception):
    """Invalid discovery, authentication, response or other request failure."""


class PyHslUnavailable(PyHslError):
    """Run Control is absent or its instance could not be verified."""


class PyHslClosed(PyHslUnavailable):
    """Discovery is missing or the local connection was refused."""


class PyHslTimeout(PyHslError):
    """Run Control may still be processing the request."""


class PyHslRefusal(PyHslError):
    """Run Control refused the request (HTTP 409)."""


PYHSL_INSTALL = Path(r'C:\PyHSL')


def configured_pyhsl_data_directory():
    override = os.environ.get('ROBOTCONTROL_PYHSL_DATA_DIR', '').strip()
    if override:
        return Path(override)
    data = json.loads((PYHSL_INSTALL / 'current.json').read_text(encoding='utf-8')).get('data')
    if not isinstance(data, str) or not data.strip():
        raise ValueError('Missing PyHSL data folder')
    return Path(data)


def pyhsl_data_directory():
    try:
        return configured_pyhsl_data_directory()
    except (OSError, ValueError, AttributeError):
        return PYHSL_INSTALL / 'data'


class _DeadlineSocket(socket.socket):
    """Use one deadline for connection, headers and body, even across partial reads."""

    def connect_loopback(self, port, deadline):
        self.deadline = deadline
        if os.name == 'nt':
            import ctypes
            # SIO_TCP_INITIAL_RTO, default RTT and TCP_INITIAL_RTO_NO_SYN_RETRANSMISSIONS.
            # A refused local port otherwise takes Windows about two seconds to report.
            winsock = ctypes.windll.ws2_32
            if winsock.WSAIoctl(ctypes.c_size_t(self.fileno()), 0x98000011, b'\x00\x00\xfe\x00', 4,
                                None, 0, ctypes.byref(ctypes.c_ulong()), None, None):
                raise ctypes.WinError(winsock.WSAGetLastError())
        self._set_remaining_timeout()
        self.connect(('127.0.0.1', port))
        self._set_remaining_timeout()

    def _set_remaining_timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        self.settimeout(remaining)

    def recv_into(self, *args):
        self._set_remaining_timeout()
        return super().recv_into(*args)


class PyHslClient:
    def __init__(self, data_dir=None, *, timeout=2, deadline=None):
        self.data_dir = data_dir
        self.timeout = timeout
        self.deadline = deadline

    def _request(self, url, path, *, token='', method='GET', data=None, timeout=None,
                 max_bytes=None):
        connection = http.client.HTTPConnection('127.0.0.1', url.port or 80,
                                                timeout=timeout or self.timeout)
        try:
            if self.deadline is not None:
                connection.sock = _DeadlineSocket()
                connection.sock.connect_loopback(connection.port, self.deadline)
            headers = {'Authorization': f'Bearer {token}'} if token else {}
            body = json.dumps(data) if data is not None else None
            if body is not None:
                headers['Content-Type'] = 'application/json'
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            # Replace the token before decoding or exposing any server text.
            raw = response.read(max_bytes + 1) if max_bytes is not None else response.read()
            if max_bytes is not None and len(raw) > max_bytes:
                raise PyHslError('PyHSL response is too large')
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
            raise PyHslClosed('PyHSL is unreachable') from None
        except (OSError, http.client.HTTPException):
            raise PyHslUnavailable('PyHSL is unreachable') from None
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
            raise PyHslClosed('PyHSL discovery is unavailable') from None
        except OSError:
            raise PyHslUnavailable('PyHSL discovery is unavailable') from None
        except (ValueError, KeyError, TypeError):
            raise PyHslError('PyHSL discovery is invalid') from None
        health = self._request(url, '/api/v1/health')
        if not isinstance(health, dict) or health.get('instance_id') != instance_id:
            raise PyHslUnavailable('PyHSL instance does not match discovery')
        try:
            token = (folder / 'machine-token').read_text(encoding='utf-8').strip()
        except OSError:
            raise PyHslUnavailable('PyHSL machine token is unavailable') from None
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
