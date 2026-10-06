"""HTTPS em casa: uma autoridade certificadora local ("certificado da casa") e o certificado do servidor.

Navegadores só liberam microfone e câmera em conexão segura. Com HTTP, o app funciona por texto; para falar com o Bip
pelo iPhone, instala-se uma vez o certificado da casa (o app ensina: abrir `/ca.mobileconfig` no iPhone, instalar o perfil
e ativar a confiança). A autoridade vale 10 anos e fica no notebook; o certificado do servidor dura 397 dias (limite da
Apple), cobre `bip.local`, o nome Bonjour do notebook, `localhost` e os IPs da rede, e é reemitido sozinho quando o IP muda
ou está para vencer — os aparelhos continuam confiando, porque confiam na autoridade.
"""

from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

LEAF_DAYS = 397
RENEW_BEFORE_DAYS = 30


@dataclass
class CertBundle:
    ca_cert: Path
    ca_der: Path
    cert: Path
    key: Path
    names: list[str]
    ips: list[str]
    fingerprint: str
    renewed: bool = False


def _write(path: Path, data: bytes, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    if private:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, path)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def ensure_certs(directory: Path, names: list[str], ips: list[str], *, robot: str = "Bip") -> CertBundle:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    d = Path(directory)
    ca_key_p, ca_cert_p, ca_der_p = d / "ca.key", d / "ca.pem", d / "ca.crt"
    key_p, cert_p = d / "server.key", d / "server.pem"
    renewed = False

    # ---- autoridade da casa
    if ca_key_p.exists() and ca_cert_p.exists():
        ca_key = serialization.load_pem_private_key(ca_key_p.read_bytes(), password=None)
        ca_cert = x509.load_pem_x509_certificate(ca_cert_p.read_bytes())
    else:
        ca_key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{robot} — certificado da casa"),
                             x509.NameAttribute(NameOID.ORGANIZATION_NAME, f"{robot} (rede local)")])
        ca_cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(ca_key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(_now() - dt.timedelta(days=1))
                   .not_valid_after(_now() + dt.timedelta(days=3650))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                   .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                                key_encipherment=False, data_encipherment=False, key_agreement=False,
                                                encipher_only=False, decipher_only=False), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
                   .sign(ca_key, hashes.SHA256()))
        _write(ca_key_p, ca_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()), private=True)
        _write(ca_cert_p, ca_cert.public_bytes(serialization.Encoding.PEM))
        renewed = True
    if not ca_der_p.exists() or renewed:
        _write(ca_der_p, ca_cert.public_bytes(serialization.Encoding.DER))

    # ---- certificado do servidor (reemitido se faltar nome/IP ou estiver vencendo)
    want_names = sorted(set(names))
    want_ips = sorted(set(ips) | {"127.0.0.1"})
    need = True
    if key_p.exists() and cert_p.exists():
        try:
            leaf = x509.load_pem_x509_certificate(cert_p.read_bytes())
            san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            have_names = set(san.get_values_for_type(x509.DNSName))
            have_ips = {str(i) for i in san.get_values_for_type(x509.IPAddress)}
            not_after = leaf.not_valid_after_utc if hasattr(leaf, "not_valid_after_utc") else leaf.not_valid_after.replace(tzinfo=dt.timezone.utc)
            fresh = not_after - _now() > dt.timedelta(days=RENEW_BEFORE_DAYS)
            same_ca = leaf.issuer == ca_cert.subject
            need = not (fresh and same_ca and set(want_names) <= have_names and set(want_ips) <= have_ips)
        except Exception:  # noqa: BLE001 - arquivo estranho: emite de novo
            need = True
    if need:
        key = ec.generate_private_key(ec.SECP256R1())
        alt = [x509.DNSName(n) for n in want_names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in want_ips]
        leaf = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, want_names[0] if want_names else "bip.local")]))
                .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(_now() - dt.timedelta(days=1)).not_valid_after(_now() + dt.timedelta(days=LEAF_DAYS))
                .add_extension(x509.SubjectAlternativeName(alt), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, key_cert_sign=False, crl_sign=False,
                                             content_commitment=False, data_encipherment=False, key_agreement=True,
                                             encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                .sign(ca_key, hashes.SHA256()))
        _write(key_p, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()), private=True)
        # cadeia: servidor + autoridade (alguns clientes precisam da autoridade na cadeia)
        _write(cert_p, leaf.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(serialization.Encoding.PEM))
        renewed = True
    fp = ca_cert.fingerprint(hashes.SHA256()).hex(":").upper()
    return CertBundle(ca_cert=ca_cert_p, ca_der=ca_der_p, cert=cert_p, key=key_p, names=want_names, ips=want_ips, fingerprint=fp,
                      renewed=renewed)


def mobileconfig(ca_der: bytes, *, robot: str = "Bip") -> bytes:
    """Perfil de configuração do iOS/iPadOS/macOS com a autoridade da casa (instala com dois toques)."""
    b64 = base64.b64encode(ca_der).decode()
    lines = "\n".join(b64[i:i + 64] for i in range(0, len(b64), 64))
    u1, u2 = str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
    <dict>
      <key>PayloadCertificateFileName</key><string>bip-casa.crt</string>
      <key>PayloadContent</key>
      <data>
{lines}
      </data>
      <key>PayloadDescription</key><string>Permite conversar com o {robot} por voz neste aparelho (conexão segura na rede de casa).</string>
      <key>PayloadDisplayName</key><string>{robot} — certificado da casa</string>
      <key>PayloadIdentifier</key><string>local.bip.casa.ca.{u2}</string>
      <key>PayloadType</key><string>com.apple.security.root</string>
      <key>PayloadUUID</key><string>{u2}</string>
      <key>PayloadVersion</key><integer>1</integer>
    </dict>
  </array>
  <key>PayloadDescription</key><string>Certificado da rede de casa do {robot}. Depois de instalar, ative em Ajustes › Geral › Sobre › Ajustes de Confiança de Certificados.</string>
  <key>PayloadDisplayName</key><string>{robot} em casa</string>
  <key>PayloadIdentifier</key><string>local.bip.casa</string>
  <key>PayloadOrganization</key><string>{robot}</string>
  <key>PayloadRemovalDisallowed</key><false/>
  <key>PayloadType</key><string>Configuration</string>
  <key>PayloadUUID</key><string>{u1}</string>
  <key>PayloadVersion</key><integer>1</integer>
</dict>
</plist>
"""
    return xml.encode("utf-8")
