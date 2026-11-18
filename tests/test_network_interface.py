import errno
import socket
import ssl
import urllib.request

from types import SimpleNamespace

import pytest

import kctl.network as network

from kctl.core import CTL_HOST, HOME_URL, Cancelled, Failure
from kctl.network import (
  HTTP,
  _BoundHTTPSConnection,
  _BoundHTTPSHandler,
  _bound_connection,
  _interface_device,
  new_jar,
)


DEVICE = b"wlan0\x00"


@pytest.fixture
def interfaces(monkeypatch):
  calls = []
  monkeypatch.setattr(network.sys, "platform", "linux")
  monkeypatch.setattr(socket, "SO_BINDTODEVICE", 25, raising=False)

  def lookup(name):
    calls.append(name)
    return 2

  monkeypatch.setattr(socket, "if_nametoindex", lookup, raising=False)
  return calls


@pytest.fixture
def sockets(monkeypatch, interfaces):
  state = SimpleNamespace(
    addresses=[
      (
        socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "",
        ("2001:db8::1", 443, 0, 0),
      ),
      (
        socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "",
        ("192.0.2.1", 443),
      ),
    ],
    resolutions=[],
    created=[],
    failures={},
    binding_error=None,
  )

  class Socket:
    def __init__(self, family, kind, protocol):
      self.parameters = family, kind, protocol
      self.events = []
      self.closed = False
      state.created.append(self)

    def settimeout(self, timeout):
      self.events.append(("timeout", timeout))

    def setsockopt(self, level, option, value):
      self.events.append(("option", level, option, value))
      if option == socket.SO_BINDTODEVICE and state.binding_error is not None:
        raise state.binding_error

    def bind(self, address):
      self.events.append(("source", address))

    def connect(self, address):
      self.events.append(("connect", address))
      error = state.failures.get(address)
      if error is not None:
        raise error

    def close(self):
      self.events.append(("close",))
      self.closed = True

  def resolve(*args):
    state.resolutions.append(args)
    return state.addresses

  def unexpected(*args, **kwargs):
    pytest.fail("bound transport attempted an ordinary connection")

  monkeypatch.setattr(socket, "socket", Socket)
  monkeypatch.setattr(socket, "getaddrinfo", resolve)
  monkeypatch.setattr(socket, "create_connection", unexpected)
  return state


def connect(timeout=30, source_address=None):
  return _bound_connection(
    (CTL_HOST, 443),
    timeout,
    source_address,
    interface="wlan0",
    device=DEVICE,
  )


def test_interface_validation_returns_a_terminated_device_name(interfaces):
  assert _interface_device("wlan0") == DEVICE
  assert interfaces == ["wlan0"]


@pytest.mark.parametrize(
  "name",
  [None, 1, "", " wlan0", "wlan0 ", "wl an0", "wl/an0", "wl\x00an0",
   "wl\nan0", "x" * 16, "한" * 6],
)
def test_invalid_interface_names_do_not_reach_lookup(interfaces, name):
  with pytest.raises(Failure, match="invalid network interface name"):
    _interface_device(name)

  assert interfaces == []


@pytest.mark.parametrize("missing", ["platform", "SO_BINDTODEVICE", "if_nametoindex"])
def test_binding_requires_supported_linux_runtime(interfaces, monkeypatch, missing):
  if missing == "platform":
    monkeypatch.setattr(network.sys, "platform", "darwin")
  else:
    monkeypatch.delattr(socket, missing)

  with pytest.raises(Failure, match="Linux device-binding support"):
    _interface_device("wlan0")

  assert interfaces == []


def test_missing_interface_fails_before_tls_configuration(interfaces, monkeypatch):
  def missing(name):
    raise OSError("private lookup detail")

  def unexpected():
    pytest.fail("unavailable interface reached TLS initialization")

  monkeypatch.setattr(socket, "if_nametoindex", missing)
  monkeypatch.setattr(network, "tls_context", unexpected)

  with pytest.raises(Failure) as captured:
    HTTP(new_jar(), 10, interface="wlan0")

  assert captured.value.message == "network interface wlan0 is unavailable"


def test_socket_is_bound_once_before_connecting(sockets):
  stream = connect()

  assert sockets.resolutions == [(CTL_HOST, 443, 0, socket.SOCK_STREAM)]
  assert sockets.created == [stream]
  assert stream.parameters == sockets.addresses[0][:3]
  assert stream.events == [
    ("timeout", 30),
    ("option", socket.SOL_SOCKET, socket.SO_BINDTODEVICE, DEVICE),
    ("connect", sockets.addresses[0][4]),
  ]
  assert not stream.closed
  stream.close()


@pytest.mark.parametrize("timeout", [None, socket._GLOBAL_DEFAULT_TIMEOUT])
def test_connection_factory_preserves_standard_timeout_semantics(sockets, timeout):
  stream = connect(timeout=timeout)

  expected = [] if timeout is socket._GLOBAL_DEFAULT_TIMEOUT else [
    ("timeout", None),
  ]
  assert [event for event in stream.events if event[0] == "timeout"] == expected
  stream.close()


def test_source_address_is_applied_without_rebinding_device(sockets):
  source = ("::", 0)
  stream = connect(source_address=source)

  assert stream.events[-2:] == [
    ("source", source),
    ("connect", sockets.addresses[0][4]),
  ]
  assert sum(
    event[:3] == ("option", socket.SOL_SOCKET, socket.SO_BINDTODEVICE)
    for event in stream.events
  ) == 1
  stream.close()


def test_address_fallback_closes_failed_socket_and_binds_the_next(sockets):
  sockets.failures[sockets.addresses[0][4]] = OSError(
    errno.ENETUNREACH, "private detail"
  )

  stream = connect()

  first, second = sockets.created
  assert first.closed
  assert stream is second
  assert not second.closed
  assert second.parameters == sockets.addresses[1][:3]

  for candidate in sockets.created:
    assert candidate.events[:2] == [
      ("timeout", 30),
      ("option", socket.SOL_SOCKET, socket.SO_BINDTODEVICE, DEVICE),
    ]

  stream.close()


def test_exhausted_addresses_close_all_sockets_and_raise_last_error(sockets):
  for address in sockets.addresses:
    sockets.failures[address[4]] = OSError(errno.ENETUNREACH, "private detail")
  last = sockets.failures[sockets.addresses[-1][4]]

  with pytest.raises(OSError) as captured:
    connect()

  assert captured.value is last
  assert len(sockets.created) == 2
  assert all(stream.closed for stream in sockets.created)


def test_binding_failure_is_not_retried_or_exposed_as_arbitrary_text(sockets):
  sockets.binding_error = PermissionError(errno.EPERM, "private detail")

  with pytest.raises(Failure) as captured:
    connect()

  assert captured.value.message == (
    "cannot bind HTTPS connection to wlan0: operation not permitted"
  )
  assert len(sockets.created) == 1
  assert sockets.created[0].closed
  assert not any(event[0] == "connect" for event in sockets.created[0].events)


@pytest.mark.parametrize("error", [KeyboardInterrupt(), Cancelled()])
def test_cancellation_closes_socket_without_address_fallback(sockets, error):
  sockets.failures[sockets.addresses[0][4]] = error

  with pytest.raises(type(error)) as captured:
    connect()

  assert captured.value is error
  assert len(sockets.created) == 1
  assert sockets.created[0].closed


def test_empty_resolution_fails_without_creating_a_socket(sockets):
  sockets.addresses = []

  with pytest.raises(OSError, match="no resolved addresses"):
    connect()

  assert sockets.created == []


def test_dns_failure_does_not_create_a_socket(sockets, monkeypatch):
  error = socket.gaierror(socket.EAI_AGAIN, "private resolver detail")

  def fail(*args):
    raise error

  monkeypatch.setattr(socket, "getaddrinfo", fail)

  with pytest.raises(socket.gaierror) as captured:
    connect()

  assert captured.value is error
  assert sockets.created == []


def test_https_handler_uses_standard_tls_on_the_bound_socket(sockets, monkeypatch):
  context = ssl.create_default_context()
  wrapped = []

  def wrap(stream, *, server_hostname):
    wrapped.append((stream, server_hostname))
    return stream

  monkeypatch.setattr(context, "wrap_socket", wrap)
  handler = _BoundHTTPSHandler(context, "wlan0", DEVICE)
  request = urllib.request.Request(HOME_URL)
  result = object()

  def open_connection(factory, incoming, **kwargs):
    assert incoming is request
    assert kwargs == {"context": context}
    connection = factory(CTL_HOST, timeout=30, **kwargs)
    assert isinstance(connection, _BoundHTTPSConnection)

    try:
      connection.connect()
      assert connection.sock is sockets.created[0]
      assert wrapped == [(connection.sock, CTL_HOST)]
      assert context.check_hostname
      assert context.verify_mode == ssl.CERT_REQUIRED
    finally:
      connection.close()

    return result

  monkeypatch.setattr(handler, "do_open", open_connection)

  assert handler.https_open(request) is result
  assert len(sockets.created) == 1
  stream = sockets.created[0]
  assert stream.closed
  assert sum(
    event[:3] == ("option", socket.SOL_SOCKET, socket.SO_BINDTODEVICE)
    for event in stream.events
  ) == 1


@pytest.mark.parametrize("failure", ["binding", "certificate"])
def test_real_urllib_path_closes_failed_connection_without_fallback(
  sockets, monkeypatch, failure
):
  context = ssl.create_default_context()
  handshakes = []

  def wrap(stream, *, server_hostname):
    handshakes.append(server_hostname)
    raise ssl.SSLCertVerificationError("private certificate detail")

  monkeypatch.setattr(context, "wrap_socket", wrap)
  monkeypatch.setattr(network, "tls_context", lambda: context)
  if failure == "binding":
    sockets.binding_error = PermissionError(errno.EPERM, "private binding detail")

  client = HTTP(new_jar(), 10, interface="wlan0")

  with pytest.raises(Failure) as captured:
    with client.open(HOME_URL, data=b"password=secret"):
      pytest.fail("failed connection returned a response")

  expected = (
    "cannot bind HTTPS connection to wlan0: operation not permitted"
    if failure == "binding"
    else "TLS certificate verification failed"
  )
  assert captured.value.message == expected
  assert handshakes == ([] if failure == "binding" else [CTL_HOST])
  assert len(sockets.created) == 1
  assert sockets.created[0].closed
  assert client.requests == 1
