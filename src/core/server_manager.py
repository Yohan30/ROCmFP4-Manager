"""Gestion de plusieurs instances de serveur llama-server."""

from typing import Callable

from src.core.server_controller import ServerController
from src.utils.config import Config


class ServerManager:
    """Détient un ServerController par instance et route les événements."""

    def __init__(self, config: Config):
        self.config = config
        self._controllers: dict[str, ServerController] = {}
        self._listeners: list[Callable] = []
        for iid in self.config.instance_ids():
            self._add_controller(iid)

    def _add_controller(self, instance_id: str):
        ctrl = ServerController(self.config, instance_id)
        ctrl.add_listener(
            lambda event, data, iid=instance_id: self._forward(iid, event, data)
        )
        self._controllers[instance_id] = ctrl

    def _forward(self, instance_id: str, event: str, data):
        for cb in self._listeners:
            try:
                cb(instance_id, event, data)
            except Exception:
                pass

    def add_listener(self, callback: Callable):
        # Les contrôleurs relaient déjà leurs événements à _forward(), qui
        # appelle les listeners du manager : ne pas les enregistrer aussi sur
        # chaque contrôleur (double appel, et signature différente).
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable):
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass

    def controller(self, instance_id: str) -> ServerController:
        return self._controllers[instance_id]

    def ids(self) -> list[str]:
        return list(self._controllers.keys())

    def add_instance(self) -> str:
        iid = self.config.add_instance()
        self.config.save()
        self._add_controller(iid)
        return iid

    def remove_instance(self, instance_id: str):
        """Retire une instance puis renumérote celles qui restent.

        Les contrôleurs sont remappés sur les nouveaux identifiants dans
        l'ordre, et chacun récupère son numéro : sinon la configuration lue
        par un contrôleur (« port », « last_model ») désignerait une autre
        instance après la renumérotation.
        """
        remaining = [i for i in self.ids() if i != instance_id]
        ctrl = self._controllers.pop(instance_id, None)
        if ctrl is not None:
            try:
                # Instance retirée de l'UI : ne pas tuer un moteur lancé hors
                # du manager (NInfer systemd par exemple).
                ctrl.stop(stop_adopted=False)
            except Exception:
                pass

        self.config.remove_instance(instance_id)   # supprime, renumérote, écrit
        new_ids = self.config.instance_ids()
        remapped = {}
        for new_id, old_id in zip(new_ids, remaining):
            controller = self._controllers.pop(old_id, None)
            if controller is None:
                continue
            controller.renumber(new_id)
            remapped[new_id] = controller
        self._controllers = remapped
        # Toute instance sans contrôleur (config éditée à la main) en reçoit un
        for iid in new_ids:
            if iid not in self._controllers:
                self._add_controller(iid)

    def stop_all(self):
        for ctrl in self._controllers.values():
            try:
                ctrl.stop(stop_adopted=False)
            except Exception:
                pass

    def any_running(self) -> bool:
        return any(c.is_running for c in self._controllers.values())
