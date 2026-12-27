"""Bounded ArduinoOTA sender, modern SHA256 authentication only.

Protocol checked against Arduino-ESP32 3.3.11 espota.py and ArduinoOTA.cpp.
No retries, no shell, no secret logging, no discovery or filesystem writes.
ArduinoOTA authenticates the sender but does NOT encrypt firmware bytes.
"""
import hashlib
import ipaddress
import re
import secrets
import socket
import time


class UploadError(RuntimeError):
    pass


def auth_response(password, nonce, cnonce):
    if not re.fullmatch(r'[0-9a-f]{64}', nonce):
        raise UploadError('unsupported_authentication')
    password_hash = hashlib.sha256(password.encode()).hexdigest()
    key = hashlib.pbkdf2_hmac('sha256', password_hash.encode(), (nonce+':'+cnonce).encode(), 10000)
    return hashlib.sha256((key.hex()+':'+nonce+':'+cnonce).encode()).hexdigest()


def upload(host, port, data, password, *, local_host='0.0.0.0', timeout=10,
           total_timeout=180, progress=lambda value: None):
    """Call only after workflow confirmation. A returned OK is not reboot proof."""
    address = ipaddress.IPv4Address(host)
    if address.is_multicast or address.is_unspecified or address == ipaddress.IPv4Address('255.255.255.255'):
        raise UploadError('invalid_target')
    if type(port) is not int or not 1 <= port <= 65535 or not password:
        raise UploadError('missing_ota_credentials')
    deadline = time.monotonic() + total_timeout
    def bounded(sock):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UploadError('upload_timeout')
        sock.settimeout(min(timeout, remaining))
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            listener.bind((local_host, 0));listener.listen(1)
            udp.connect((str(address), port))  # kernel accepts replies from this peer only
            invitation = f'0 {listener.getsockname()[1]} {len(data)} {hashlib.md5(data).hexdigest()}\n'
            bounded(udp);udp.send(invitation.encode());reply = udp.recv(128)
            match = re.fullmatch(rb'AUTH ([0-9a-f]{64})', reply)
            if not match:
                # Reject unauthenticated OK, malformed challenge and legacy downgrade.
                raise UploadError('authenticated_ota_required')
            nonce, cnonce = match[1].decode(), secrets.token_hex(32)
            response = auth_response(password, nonce, cnonce)
            bounded(udp);udp.send(f'200 {cnonce} {response}\n'.encode())
            if udp.recv(128) != b'OK':
                raise UploadError('authentication_failed')
            bounded(listener);connection, peer = listener.accept()
            with connection:
                if peer[0] != str(address):
                    raise UploadError('unexpected_upload_peer')
                response_bytes = bytearray()
                # Arduino acknowledges each read, not necessarily each TCP send.
                # A send is at most 1024 bytes; accept fragmented digit replies.
                for offset in range(0, len(data), 1024):
                    bounded(connection);connection.sendall(data[offset:offset+1024])
                    bounded(connection);ack = connection.recv(64)
                    if not ack or any(c not in b'0123456789OK' for c in ack):
                        raise UploadError('upload_ack_failed')
                    response_bytes.extend(ack)
                    if len(response_bytes) > 128:
                        del response_bytes[:-128]
                    sent = min(offset+1024, len(data))
                    if any(c in b'OK' for c in response_bytes) and sent != len(data):
                        raise UploadError('premature_upload_success')
                    progress(int(sent * 100 / len(data)))
                # Final OK can share the last numeric ACK or arrive fragmented.
                while not re.fullmatch(rb'[0-9]*OK', response_bytes):
                    bounded(connection);reply = connection.recv(64)
                    if not reply or any(c not in b'0123456789OK' for c in reply):
                        raise UploadError('device_did_not_accept_image')
                    response_bytes.extend(reply)
                    if len(response_bytes) > 128:
                        del response_bytes[:-128]
    except (TimeoutError, OSError) as exc:
        raise UploadError('upload_connection_failed') from exc
