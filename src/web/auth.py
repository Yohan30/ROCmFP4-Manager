"""Authentification de l'interface web.

Le backend n'est pas un site public : dès qu'il écoute sur autre chose que la
boucle locale, il exige un mot de passe (clé ``web_password`` de la config).
Les sessions sont des jetons en mémoire, à durée limitée, portés par un cookie
``HttpOnly`` — rien à écrire sur disque, rien à invalider manuellement.
"""

import hashlib
import hmac
import secrets
import time
from http.cookies import SimpleCookie

COOKIE_NAME = "rocmfp4_session"
SESSION_TTL = 12 * 3600

# Routes toujours accessibles, même sans session.
PUBLIC_PATHS = {"/api/health", "/login", "/favicon.ico"}


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"),
                    hashlib.sha256).hexdigest()


class AuthManager:
    """Sessions **sans état** : le cookie porte son échéance et sa signature.

    Une session en mémoire mourrait à chaque redémarrage du service (donc à
    chaque mise à jour) ; ici, la signature dépend du mot de passe, ce qui
    permet aussi d'invalider toutes les sessions en le changeant.
    """

    def __init__(self, config, bind_host: str = "127.0.0.1"):
        self.config = config
        self.bind_host = bind_host

    # -- état -------------------------------------------------------------
    @property
    def password(self) -> str:
        return str(self.config.get("web_password", "") or "")

    @property
    def exposed(self) -> bool:
        """Vrai si le port est joignable depuis le réseau."""
        return self.bind_host not in ("127.0.0.1", "localhost", "::1")

    @property
    def required(self) -> bool:
        return self.exposed or bool(self.password)

    # -- sessions ---------------------------------------------------------
    def issue_token(self, ttl: int = SESSION_TTL) -> str:
        """Fabrique un jeton valide sans passer par le formulaire.

        Réservé au **même hôte** : la fenêtre native du serveur (QWebEngine) le
        pose dans son magasin de cookies pour ne pas redemander le mot de passe
        à chaque connexion. Le secret est celui du fichier de config ; quiconque
        peut le lire a déjà le contrôle total de la machine, il n'y a donc pas
        de privilège supplémentaire accordé ici.
        """
        if self.exposed and not self.password:
            raise RuntimeError("mot de passe web requis quand l'interface est exposée")
        expiry = int(time.time()) + int(ttl)
        payload = f"{expiry}:{secrets.token_hex(8)}"
        return f"{payload}:{_sign(self.password or 'local', payload)}"

    def login(self, password: str) -> str:
        """Retourne un jeton de session, ou "" si le mot de passe est faux."""
        expected = self.password
        if not expected:
            # Pas de mot de passe configuré : jeton inutile si exposé.
            return "" if self.exposed else self.issue_token()
        if not secrets.compare_digest(password or "", expected):
            return ""
        return self.issue_token()

    def logout(self, token: str):
        """Rien à invalider côté serveur : le client efface son cookie."""
        _ = token

    def token_from_headers(self, raw_cookie: str) -> str:
        if not raw_cookie:
            return ""
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:
            return ""
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else ""

    def valid(self, token: str) -> bool:
        if not token:
            return False
        parts = token.rsplit(":", 1)
        if len(parts) != 2:
            return False
        payload, signature = parts
        secret = self.password or "local"
        if not hmac.compare_digest(_sign(secret, payload), signature):
            return False
        try:
            expiry = int(payload.split(":", 1)[0])
        except (ValueError, IndexError):
            return False
        return expiry >= time.time()
