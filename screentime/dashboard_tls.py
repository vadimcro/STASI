# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Issue a dashboard identity with the OpenSSL library bundled with Python."""
import _ssl
from contextlib import ExitStack
import ctypes as c
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
import secrets
import sys


@dataclass(frozen=True)
class Identity:
    root_pem: bytes
    server_pem: bytes
    private_key_pem: bytes


class Extensions(c.Structure):
    _fields_ = [("flags", c.c_int)] + [(name, c.c_void_p) for name in (
        "issuer", "subject", "request", "crl", "methods", "database", "issuer_key",
    )]


def issue_identity(address):
    address = str(IPv4Address(address))
    if sys.platform == "win32":
        library = Path(sys.executable).with_name("libcrypto-3.dll")
        if not library.is_file():
            library = Path(_ssl.__file__).with_name("libcrypto-3.dll")
    else:
        library = _ssl.__file__
    crypto = c.CDLL(str(library))
    ptr, integer, string = c.c_void_p, c.c_int, c.c_char_p

    def bind(name, result, *args):
        function = getattr(crypto, name)
        function.restype = result
        function.argtypes = args
        return function

    new_key = bind("EVP_PKEY_CTX_new_id", ptr, integer, ptr)
    free_context = bind("EVP_PKEY_CTX_free", None, ptr)
    begin_key = bind("EVP_PKEY_keygen_init", integer, ptr)
    set_bits = bind("EVP_PKEY_CTX_set_rsa_keygen_bits", integer, ptr, integer)
    generate = bind("EVP_PKEY_keygen", integer, ptr, c.POINTER(ptr))
    free_key = bind("EVP_PKEY_free", None, ptr)
    new_certificate = bind("X509_new", ptr)
    free_certificate = bind("X509_free", None, ptr)
    set_version = bind("X509_set_version", integer, ptr, c.c_long)
    get_serial = bind("X509_get_serialNumber", ptr, ptr)
    set_serial = bind("ASN1_INTEGER_set_uint64", integer, ptr, c.c_uint64)
    not_before = bind("X509_getm_notBefore", ptr, ptr)
    not_after = bind("X509_getm_notAfter", ptr, ptr)
    adjust_time = bind("X509_gmtime_adj", ptr, ptr, c.c_long)
    subject_name = bind("X509_get_subject_name", ptr, ptr)
    add_name = bind("X509_NAME_add_entry_by_txt", integer, ptr, string, integer, string, integer, integer, integer)
    set_issuer = bind("X509_set_issuer_name", integer, ptr, ptr)
    set_public_key = bind("X509_set_pubkey", integer, ptr, ptr)
    init_extensions = bind("X509V3_set_ctx", None, c.POINTER(Extensions), ptr, ptr, ptr, ptr, integer)
    extension_id = bind("OBJ_txt2nid", integer, string)
    make_extension = bind("X509V3_EXT_conf_nid", ptr, ptr, c.POINTER(Extensions), integer, string)
    add_extension = bind("X509_add_ext", integer, ptr, ptr, integer)
    free_extension = bind("X509_EXTENSION_free", None, ptr)
    sha256 = bind("EVP_sha256", ptr)
    sign = bind("X509_sign", integer, ptr, ptr, ptr)
    memory_bio = bind("BIO_s_mem", ptr)
    open_bio = bind("BIO_new", ptr, ptr)
    close_bio = bind("BIO_free", integer, ptr)
    pending = bind("BIO_ctrl_pending", c.c_size_t, ptr)
    read_bio = bind("BIO_read", integer, ptr, ptr, integer)
    write_certificate = bind("PEM_write_bio_X509", integer, ptr, ptr)
    write_key = bind("PEM_write_bio_PrivateKey", integer, ptr, ptr, ptr, ptr, integer, ptr, ptr)

    def checked(value):
        if not value or isinstance(value, int) and value < 0:
            raise OSError("OpenSSL could not generate the dashboard identity.")
        return value

    def key(stack):
        context = checked(new_key(6, None))  # EVP_PKEY_RSA
        try:
            checked(begin_key(context))
            checked(set_bits(context, 2048))
            result = ptr()
            checked(generate(context, c.byref(result)))
            stack.callback(free_key, result)
            return result
        finally:
            free_context(context)

    def certificate(stack, name, public_key, days, properties, *, issuer=None, signing_key=None):
        result = checked(new_certificate())
        stack.callback(free_certificate, result)
        issuer = issuer or result
        checked(set_version(result, 2))
        checked(set_serial(get_serial(result), secrets.randbits(63) + 1))
        checked(adjust_time(not_before(result), -600))
        checked(adjust_time(not_after(result), days * 86400))
        checked(add_name(subject_name(result), b"CN", 0x1000, name.encode("ascii"), -1, -1, 0))
        checked(set_issuer(result, subject_name(issuer)))
        checked(set_public_key(result, public_key))
        context = Extensions()
        init_extensions(c.byref(context), issuer, result, None, None, 0)
        for extension, value in properties:
            item = checked(make_extension(None, c.byref(context), extension_id(extension), value))
            try:
                checked(add_extension(result, item, -1))
            finally:
                free_extension(item)
        checked(sign(result, signing_key or public_key, sha256()))
        return result

    def pem(writer, *args):
        bio = checked(open_bio(memory_bio()))
        try:
            checked(writer(bio, *args))
            buffer = c.create_string_buffer(checked(pending(bio)))
            if read_bio(bio, buffer, len(buffer)) != len(buffer):
                raise OSError("OpenSSL returned an incomplete dashboard identity.")
            return buffer.raw
        finally:
            close_bio(bio)

    with ExitStack() as stack:
        root_key = key(stack)
        root = certificate(stack, f"Screen Time {address} {secrets.token_hex(3)}", root_key, 730, (
            (b"basicConstraints", b"critical,CA:TRUE,pathlen:0"),
            (b"keyUsage", b"critical,keyCertSign,cRLSign"),
            (b"subjectKeyIdentifier", b"hash"),
            (b"nameConstraints", f"critical,permitted;IP:{address}/255.255.255.255".encode("ascii")),
        ))
        server_key = key(stack)
        leaf = certificate(stack, address, server_key, 365, (
            (b"basicConstraints", b"critical,CA:FALSE"),
            (b"keyUsage", b"critical,digitalSignature,keyEncipherment"),
            (b"extendedKeyUsage", b"serverAuth"),
            (b"subjectKeyIdentifier", b"hash"),
            (b"authorityKeyIdentifier", b"keyid:always"),
            (b"subjectAltName", f"IP:{address}".encode("ascii")),
        ), issuer=root, signing_key=root_key)
        return Identity(pem(write_certificate, root), pem(write_certificate, leaf),
                        pem(write_key, server_key, None, None, 0, None, None))
