"""Système de traduction simple pour ROCmFP4 Manager."""

from typing import Optional


class I18n:
    """Gère les chaînes traduites. Par défaut: anglais."""

    _instance = None

    def __init__(self, lang: str = "en"):
        self._lang = lang
        self._strings = self._load_strings()

    @classmethod
    def instance(cls, lang: Optional[str] = None):
        if cls._instance is None:
            cls._instance = cls(lang or "en")
        elif lang is not None:
            cls._instance.set_lang(lang)
        return cls._instance

    def set_lang(self, lang: str):
        self._lang = lang
        self._strings = self._load_strings()

    @property
    def lang(self) -> str:
        return self._lang

    def t(self, key: str) -> str:
        """Retourne la chaîne traduite pour la clé donnée."""
        return self._strings.get(key, {}).get(self._lang,
               self._strings.get(key, {}).get("en", key))

    def _load_strings(self) -> dict:
        return {
            # --- Général ---
            "app_name": {"en": "ROCmFP4 Manager", "fr": "ROCmFP4 Manager"},
            "ready": {"en": "Ready", "fr": "Prêt"},
            "save": {"en": "Save", "fr": "Sauvegarder"},
            "reset": {"en": "Reset", "fr": "Réinitialiser"},
            "cancel": {"en": "Cancel", "fr": "Annuler"},
            "close": {"en": "Close", "fr": "Fermer"},
            "browse": {"en": "Browse", "fr": "Parcourir"},
            "open": {"en": "Open", "fr": "Ouvrir"},
            "copy": {"en": "Copy", "fr": "Copier"},
            "delete": {"en": "Delete", "fr": "Supprimer"},
            "refresh": {"en": "Refresh", "fr": "Rafraîchir"},
            "search": {"en": "Search", "fr": "Rechercher"},
            "download": {"en": "Download", "fr": "Télécharger"},

            # --- Serveur ---
            "server": {"en": "Server", "fr": "Serveur"},
            "server_status": {"en": "Server Status", "fr": "Statut du serveur"},
            "server_start": {"en": "Start", "fr": "Démarrer"},
            "server_stop": {"en": "Stop", "fr": "Arrêter"},
            "server_restart": {"en": "Restart", "fr": "Redémarrer"},
            "server_started": {"en": "Server is running", "fr": "Serveur actif"},
            "server_stopped": {"en": "Server stopped", "fr": "Serveur arrêté"},
            "server_starting": {"en": "Starting...", "fr": "Démarrage..."},
            "server_offline": {"en": "Server offline", "fr": "Serveur déconnecté"},
            "server_online": {"en": "Connected", "fr": "Connecté"},
            "server_logs": {"en": "Server Logs", "fr": "Logs du serveur"},

            # --- Port / API ---
            "port": {"en": "Port", "fr": "Port"},
            "api_endpoints": {"en": "API Endpoints", "fr": "Endpoints API"},
            "api_mode": {"en": "Server mode", "fr": "Mode serveur"},
            "api_mode_label": {"en": "API", "fr": "API"},
            "api_mode_chat": {"en": "API: Chat Completions", "fr": "API: Chat Completions"},
            "api_mode_responses": {"en": "API: Responses", "fr": "API: Responses"},
            "api_key": {"en": "API Key", "fr": "Clé API"},
            "api_key_disabled": {"en": "Disabled", "fr": "Désactivée"},
            "api_key_generate": {"en": "Generate", "fr": "Générer"},
            "api_chat_url": {"en": "Chat Completions", "fr": "Chat Completions"},
            "api_web_ui": {"en": "Web Interface", "fr": "Interface Web"},

            # --- Backend / Performance ---
            "backend": {"en": "Backend", "fr": "Backend"},
            "context_size": {"en": "Context Size", "fr": "Taille du contexte"},
            "batch_size": {"en": "Batch Size", "fr": "Batch size"},
            "gpu_layers": {"en": "GPU Layers", "fr": "GPU Layers"},
            "flash_attention": {"en": "Flash Attention", "fr": "Flash Attention"},
            "cache_k": {"en": "Cache K", "fr": "Cache K"},
            "cache_v": {"en": "Cache V", "fr": "Cache V"},

            # --- Modèles ---
            "models": {"en": "Models", "fr": "Modèles"},
            "models_installed": {"en": "Installed Models", "fr": "Modèles installés"},
            "models_search": {"en": "Search on HuggingFace", "fr": "Rechercher sur HuggingFace"},
            "models_folder": {"en": "Models Folder", "fr": "Dossier des modèles"},
            "model_select": {"en": "Select", "fr": "Sélectionner"},
            "model_selected": {"en": "Model selected", "fr": "Modèle sélectionné"},
            "no_model": {"en": "No model selected", "fr": "Aucun modèle sélectionné"},
            "import_lmstudio": {"en": "Import from LM Studio", "fr": "Importer depuis LM Studio"},
            "use_symlink": {"en": "Use symbolic link (save disk space)", "fr": "Utiliser un lien symbolique (économie d'espace)"},

            # --- ROCmFPX ---
            "rocmfpx": {"en": "ROCmFPX", "fr": "ROCmFPX"},
            "rocmfpx_status": {"en": "ROCmFPX Status", "fr": "Statut ROCmFPX"},
            "rocmfpx_clone": {"en": "Clone ROCmFPX", "fr": "Cloner ROCmFPX"},
            "rocmfpx_compile": {"en": "Compile (Strix Halo)", "fr": "Compiler (Strix Halo)"},
            "rocmfpx_check_updates": {"en": "Check for updates", "fr": "Vérifier les mises à jour"},
            "rocmfpx_changelog": {"en": "Changelog", "fr": "Changelog"},
            "rocmfpx_delete_build": {"en": "Delete build", "fr": "Supprimer le build"},
            "rocmfpx_ready": {"en": "ROCmFPX installed and compiled", "fr": "ROCmFPX installé et compilé"},
            "rocmfpx_cloned_only": {"en": "ROCmFPX cloned, not yet compiled", "fr": "ROCmFPX cloné, mais pas encore compilé"},
            "rocmfpx_not_installed": {"en": "ROCmFPX is not installed", "fr": "ROCmFPX n'est pas installé"},
            "rocmfpx_compiling": {"en": "Compiling (5-10 min)...", "fr": "Compilation (5-10 min)..."},
            "rocmfpx_build_logs": {"en": "Build Logs", "fr": "Logs de compilation"},
            "rocmfpx_build_deleted": {"en": "Build deleted. You can recompile.", "fr": "Build supprimé. Vous pouvez recompiler."},
            "rocmfpx_profile": {"en": "Profile", "fr": "Profil"},
            "rocmfpx_profile_select": {"en": "Select ROCmFPX version", "fr": "Choisir la version ROCmFPX"},
            "rocmfpx_profile_used": {"en": "Profile", "fr": "Profil"},
            "rocmfpx_profile_charlie": {"en": "ROCmFPX Standard (charlie12345)", "fr": "ROCmFPX Standard (charlie12345)"},
            "rocmfpx_profile_ciru": {"en": "CIRU Laguna V2", "fr": "CIRU Laguna V2"},
            "rocmfpx_switch_profile": {"en": "Switch profile", "fr": "Changer de profil"},
            "rocmfpx_switch_confirm": {"en": "Switch ROCmFPX profile?\n\nThe current build belongs to another profile.\nSwitching will show the status of the selected profile.", "fr": "Changer de profil ROCmFPX ?\n\nLe build actuel appartient à un autre profil.\nLe changement affichera le statut du profil sélectionné."},

            # --- Bench ---
            "bench": {"en": "Benchmark", "fr": "Benchmark"},
            "bench_config": {"en": "Benchmark Configuration", "fr": "Configuration du benchmark"},
            "bench_start": {"en": "Run Benchmark", "fr": "Lancer le bench"},
            "bench_comparison": {"en": "Comparative bench (Vulkan + ROCm)", "fr": "Bench comparatif (Vulkan + ROCm)"},
            "bench_runs": {"en": "Number of runs", "fr": "Nombre de runs"},
            "bench_results": {"en": "Results", "fr": "Résultats"},
            "bench_avg": {"en": "Average decode", "fr": "Moyenne decode"},
            "bench_median": {"en": "Median decode", "fr": "Médiane decode"},
            "bench_export_csv": {"en": "Export CSV", "fr": "Exporter CSV"},
            "bench_export_json": {"en": "Export JSON", "fr": "Exporter JSON"},

            # --- Chat ---
            "chat": {"en": "Chat", "fr": "Chat"},
            "chat_new": {"en": "New Chat", "fr": "Nouveau chat"},
            "chat_placeholder": {"en": "Type your message...", "fr": "Pose ta question ici..."},
            "chat_send": {"en": "Send", "fr": "Envoyer"},
            "chat_stop": {"en": "Stop", "fr": "Arrêter"},
            "chat_writing": {"en": "Writing...", "fr": "Écriture..."},
            "chat_system_prompt": {"en": "System Prompt", "fr": "System Prompt"},
            "chat_temp": {"en": "Temp", "fr": "Temp"},
            "chat_max_tokens": {"en": "Max Tokens", "fr": "Max Tokens"},
            "chat_no_server": {"en": "Server is not running.\nStart it from the Server tab.", "fr": "Le serveur n'est pas en cours d'exécution.\nDémarrez-le depuis l'onglet Serveur."},

            # --- Settings ---
            "settings": {"en": "Settings", "fr": "Paramètres"},
            "settings_autostart": {"en": "Auto-start", "fr": "Auto-démarrage"},
            "settings_autostart_app": {"en": "Launch ROCmFP4 Manager at system startup", "fr": "Lancer ROCmFP4 Manager au démarrage du système"},
            "settings_autostart_server": {"en": "Auto-start server with last used model", "fr": "Démarrer automatiquement le serveur avec le dernier modèle utilisé"},
            "settings_silent": {"en": "Start silently (minimized to system tray)", "fr": "Démarrer silencieusement (minimisé dans la barre système)"},
            "settings_service_active": {"en": "Auto-start service: active", "fr": "Service d'auto-démarrage: actif"},
            "settings_service_inactive": {"en": "Auto-start service: inactive", "fr": "Service d'auto-démarrage: inactif"},
            "settings_language": {"en": "Language", "fr": "Langue"},
            "settings_paths": {"en": "Paths", "fr": "Chemins"},
            "settings_about": {"en": "About", "fr": "À propos"},
            "settings_saved": {"en": "Settings saved", "fr": "Paramètres sauvegardés"},

            # --- Configuration ---
            "config": {"en": "Configuration", "fr": "Configuration"},
            "config_model": {"en": "Model", "fr": "Modèle"},
            "config_mtp": {"en": "MTP Companion", "fr": "MTP Companion"},
            "config_performance": {"en": "Performance", "fr": "Performance"},
            "config_cache": {"en": "K/V Cache", "fr": "Cache K/V"},
            "config_mtp_title": {"en": "MTP Speculative Decoding", "fr": "MTP Speculative Decoding"},
            "config_mtp_enable": {"en": "Enable MTP (self-speculative decoding)", "fr": "Activer le MTP (self-speculative decoding)"},
            "config_server": {"en": "Server", "fr": "Serveur"},
            "config_advanced": {"en": "Advanced arguments (optional)", "fr": "Arguments avancés (optionnel)"},
            "config_reasoning": {"en": "Reasoning format", "fr": "Format de raisonnement"},
            "config_saved": {"en": "Configuration saved", "fr": "Configuration sauvegardée"},

            # --- Erreurs ---
            "error": {"en": "Error", "fr": "Erreur"},
            "warning": {"en": "Warning", "fr": "Attention"},
            "info": {"en": "Information", "fr": "Information"},
            "confirm": {"en": "Confirm", "fr": "Confirmer"},
            "confirm_delete": {"en": "This action is irreversible.", "fr": "Cette action est irréversible."},

            # --- Divers ---
            "uptime": {"en": "Uptime", "fr": "Uptime"},
            "tokens_per_sec": {"en": "Tokens/s", "fr": "Tokens/s"},
            "memory": {"en": "Memory", "fr": "Mémoire"},
            "pid": {"en": "PID", "fr": "PID"},
            "disk_space": {"en": "Free space", "fr": "Espace libre"},
            "model_name": {"en": "Model", "fr": "Modèle"},
            "main": {"en": "Main", "fr": "Principal"},
            "no_results": {"en": "No results found.", "fr": "Aucun résultat trouvé."},

            # --- MTP ---
            "mtp_nmax": {"en": "n-max", "fr": "n-max"},
            "mtp_pmin": {"en": "p-min", "fr": "p-min"},
            "mtp_psplit": {"en": "p-split", "fr": "p-split"},

            # --- Autostart ---
            "autostart_toggle": {"en": "Auto-start", "fr": "Auto-démarrage"},
            "autostart_enabled": {"en": "Auto-start: enabled", "fr": "Auto-démarrage: activé"},
            "autostart_disabled": {"en": "Auto-start: disabled", "fr": "Auto-démarrage: désactivé"},
            "instance_autostart": {"en": "Start with the app", "fr": "Démarrage automatique"},
            "instance_autostart_tip": {
                "en": "Start this instance automatically when ROCmFP4 Manager launches\n"
                      "(combined with auto-start at login, the instance is ready after boot).\n"
                      "Instances sharing the same port cannot run together.",
                "fr": "Démarre cette instance automatiquement au lancement de ROCmFP4 Manager\n"
                      "(combiné avec l'auto-démarrage à l'ouverture de session, l'instance est prête après le boot).\n"
                      "Les instances partageant le même port ne peuvent pas tourner ensemble.",
            },
            "settings_install_autostart": {"en": "Enable startup at login", "fr": "Activer au démarrage de la session"},
            "settings_uninstall_autostart": {"en": "Disable startup at login", "fr": "Désactiver au démarrage" },

            # --- Build ---
            "deps_install": {"en": "Installing dependencies...", "fr": "Installation des dépendances..."},
            "deps_check": {"en": "Checking dependencies...", "fr": "Vérification des dépendances..."},
            "clone_in_progress": {"en": "Cloning in progress...", "fr": "Clonage en cours..."},
            "clone_done": {"en": "Clone completed", "fr": "Clonage terminé"},
            "build_in_progress": {"en": "Build in progress...", "fr": "Compilation en cours..."},
            "build_done": {"en": "Build completed successfully!", "fr": "Compilation terminée avec succès !"},
            "build_failed": {"en": "Build failed", "fr": "Build échoué"},
            "update_available": {"en": "An update is available.", "fr": "Une mise à jour est disponible."},
            "up_to_date": {"en": "ROCmFPX is up to date", "fr": "ROCmFPX est à jour"},
            # --- Clés API multiples ---
            "api_keys_tab": {"en": "API keys", "fr": "API keys"},
            "api_keys_access": {"en": "Multi-key access", "fr": "Accès multi-clés"},
            "api_keys_enable": {
                "en": "Enable named API keys (global to every server)",
                "fr": "Activer les clés API nommées (globales à tous les serveurs)"},
            "api_keys_hint": {
                "en": "Keys are checked by the Responses adapter on the server port + 1 "
                      "(1413 by default) and are valid for every model: switching model never "
                      "requires a new key. /health stays open. The engine's own port keeps its "
                      "single internal key.",
                "fr": "Les clés sont vérifiées par l'adaptateur Responses, sur le port du serveur "
                      "+ 1 (1413 par défaut), et valables pour tous les modèles : changer de "
                      "modèle ne demande jamais de régénérer une clé. /health reste libre. Le "
                      "port du moteur garde sa clé interne unique."},
            "api_keys_list": {"en": "Keys", "fr": "Clés"},
            "api_keys_col_name": {"en": "Name", "fr": "Nom"},
            "api_keys_col_key": {"en": "Key", "fr": "Clé"},
            "api_keys_col_created": {"en": "Created", "fr": "Créée"},
            "api_keys_col_state": {"en": "State", "fr": "État"},
            "api_keys_col_used": {"en": "Used", "fr": "Utilisée"},
            "api_keys_new": {"en": "New key", "fr": "Nouvelle clé"},
            "api_keys_reveal": {"en": "Show", "fr": "Afficher"},
            "api_keys_copy": {"en": "Copy", "fr": "Copier"},
            "api_keys_rename": {"en": "Rename", "fr": "Renommer"},
            "api_keys_disable": {"en": "Enable / disable", "fr": "Activer / désactiver"},
            "api_keys_delete": {"en": "Delete", "fr": "Supprimer"},
            "api_keys_state_on": {"en": "active", "fr": "active"},
            "api_keys_state_off": {"en": "revoked", "fr": "révoquée"},
            "api_keys_never": {"en": "never", "fr": "jamais"},
            "api_keys_used_this_session": {"en": "this session", "fr": "cette session"},
            "api_keys_name_prompt": {"en": "Key name (client or device):",
                                     "fr": "Nom de la clé (client ou appareil) :"},
            "api_keys_created_msg": {
                "en": "Key '{name}' created:\n\n{key}\n\nCopy it now: it stays readable in the tab.",
                "fr": "Clé « {name} » créée :\n\n{key}\n\nCopiez-la : elle reste lisible dans l'onglet."},
            "api_keys_delete_confirm": {"en": "Delete key '{name}'?",
                                        "fr": "Supprimer la clé « {name} » ?"},
            "api_keys_active_count": {"en": "{count} active of {total} keys",
                                      "fr": "{count} active(s) sur {total} clé(s)"},
            "api_keys_access_card": {"en": "API access", "fr": "Accès aux API"},
            "api_keys_url_label": {"en": "Base URL (port + 1):",
                                   "fr": "URL d'accès (port + 1) :"},
            "api_keys_copied": {"en": "Copied ✓", "fr": "Copié ✓"},
            "api_keys_created_title": {"en": "Key created", "fr": "Clé créée"},
            "api_keys_created_note": {
                "en": "Key '{name}' is ready. In your client, set the base URL below and this "
                      "key as the bearer token (or x-api-key header). It keeps working whatever "
                      "model is loaded.",
                "fr": "La clé « {name} » est prête. Dans ton client, mets l'URL ci-dessous comme "
                      "adresse de base et cette clé en bearer token (ou en en-tête x-api-key). "
                      "Elle reste valable quel que soit le modèle chargé."},
        }


# Raccourci global
_i18n = None


def _(key: str) -> str:
    """Fonction de traduction globale."""
    global _i18n
    if _i18n is None:
        _i18n = I18n.instance()
    return _i18n.t(key)


def set_language(lang: str):
    global _i18n
    _i18n = I18n.instance(lang)
