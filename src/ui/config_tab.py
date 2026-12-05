"""Onglet Configuration : paramètres du serveur et lancement."""

from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QPushButton, QSpinBox, QComboBox, QCheckBox, QSlider,
    QLineEdit, QFileDialog, QGridLayout, QMessageBox,
    QApplication, QScrollArea, QFrame
)
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon

from src.utils.config import Config
from src.core.server_controller import ServerController
from src.core.server_manager import ServerManager
from src.ui.instance_bar import InstanceBar

ASSETS_DIR = Path(__file__).parent.parent.parent / "assets"


class ConfigTab(QWidget):
    """Configuration du serveur llama-server."""

    def __init__(self, config: Config, server_manager: ServerManager):
        super().__init__()
        self.config = config
        self.server_manager = server_manager
        self.current_id = "1"
        self._setup_ui()
        self._load_config()

    @property
    def server(self) -> ServerController:
        return self.server_manager.controller(self.current_id)

    def _on_instance_changed(self, instance_id: str):
        self.current_id = instance_id
        self._load_config()

    def _setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # === Sélecteur d'instance (fixe en haut, hors zone de scroll) ===
        self.instance_bar = InstanceBar(self.config, self.current_id)
        self.instance_bar.instance_changed.connect(self._on_instance_changed)
        outer.addWidget(self.instance_bar)

        # Zone scrollable : évite que les champs se chevauchent quand la
        # fenêtre est réduite (on scrolle au lieu d'écraser les widgets).
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(16)
        layout.setContentsMargins(12, 12, 12, 12)
        # Largeur minimale pour empêcher le chevauchement horizontal des champs
        content.setMinimumWidth(960)

        scroll.setWidget(content)
        outer.addWidget(scroll)

        # === Modèle ===
        model_group = QGroupBox("📦 Model")
        model_grid = QGridLayout(model_group)
        model_grid.setSpacing(10)
        model_grid.setContentsMargins(4, 4, 4, 4)
        model_grid.setColumnStretch(1, 1)  # le champ texte prend tout l'espace

        model_grid.addWidget(QLabel("GGUF File:"), 0, 0)
        self.model_path_input = QLineEdit()
        self.model_path_input.setPlaceholderText("Path to .gguf file...")
        self.model_path_input.setMinimumHeight(36)
        self.model_path_input.setToolTip("Path to the main .gguf model file")
        model_grid.addWidget(self.model_path_input, 0, 1)
        self.browse_model_btn = QPushButton("📂 Browse")
        self.browse_model_btn.setMinimumHeight(36)
        self.browse_model_btn.setMinimumWidth(100)
        self.browse_model_btn.clicked.connect(self._browse_model)
        self.model_path_input.textChanged.connect(self._on_model_path_changed)
        model_grid.addWidget(self.browse_model_btn, 0, 2)

        model_grid.addWidget(QLabel("MTP Companion:"), 1, 0)
        self.mtp_path_input = QLineEdit()
        self.mtp_path_input.setPlaceholderText("MTP .gguf file (optional)...")
        self.mtp_path_input.setMinimumHeight(36)
        self.mtp_path_input.setToolTip("MTP companion .gguf file (speculative decoding)\n"
            "Optional — leave EMPTY if the main model already contains MTP (self-speculative)\n"
            "mmproj-F32.gguf is a CLIP vision file, NOT an MTP model")
        model_grid.addWidget(self.mtp_path_input, 1, 1)
        self.browse_mtp_btn = QPushButton("📂 Browse")
        self.browse_mtp_btn.setMinimumHeight(36)
        self.browse_mtp_btn.setMinimumWidth(100)
        self.browse_mtp_btn.clicked.connect(self._browse_mtp)
        model_grid.addWidget(self.browse_mtp_btn, 1, 2)

        model_grid.addWidget(QLabel("Vision Model:"), 2, 0)
        self.mmproj_path_input = QLineEdit()
        self.mmproj_path_input.setPlaceholderText("mmproj .gguf file (optional, for vision)...")
        self.mmproj_path_input.setMinimumHeight(36)
        self.mmproj_path_input.setToolTip("mmproj-F32.gguf file for vision/multimodal capabilities\n"
            "Optional — only if the model supports images")
        model_grid.addWidget(self.mmproj_path_input, 2, 1)
        self.browse_mmproj_btn = QPushButton("📂 Browse")
        self.browse_mmproj_btn.setMinimumHeight(36)
        self.browse_mmproj_btn.setMinimumWidth(100)
        self.browse_mmproj_btn.clicked.connect(self._browse_mmproj)
        model_grid.addWidget(self.browse_mmproj_btn, 2, 2)

        model_grid.addWidget(QLabel("Draft Model:"), 3, 0)
        self.draft_path_input = QLineEdit()
        self.draft_path_input.setPlaceholderText("Draft .gguf file (optional, for speculative decoding)...")
        self.draft_path_input.setMinimumHeight(36)
        self.draft_path_input.setToolTip("External draft model for speculative decoding\n"
            "Used as --spec-draft-model when MTP is enabled\n"
            "Leave empty to use the main model as its own draft (self-speculative)")
        model_grid.addWidget(self.draft_path_input, 3, 1)
        self.browse_draft_btn = QPushButton("📂 Browse")
        self.browse_draft_btn.setMinimumHeight(36)
        self.browse_draft_btn.setMinimumWidth(100)
        self.browse_draft_btn.clicked.connect(self._browse_draft)
        model_grid.addWidget(self.browse_draft_btn, 3, 2)

        model_grid.addWidget(QLabel("Chat Template:"), 4, 0)
        self.chat_template_input = QLineEdit()
        self.chat_template_input.setPlaceholderText("Path to .jinja template file (optional)...")
        self.chat_template_input.setMinimumHeight(36)
        self.chat_template_input.setToolTip("Custom Jinja chat template file\n"
            "Uses --chat-template <file> instead of the embedded template\n"
            "Leave empty to use --jinja (embedded template from GGUF)")
        model_grid.addWidget(self.chat_template_input, 4, 1)
        self.browse_template_btn = QPushButton("📂 Browse")
        self.browse_template_btn.setMinimumHeight(36)
        self.browse_template_btn.setMinimumWidth(100)
        self.browse_template_btn.clicked.connect(self._browse_template)
        model_grid.addWidget(self.browse_template_btn, 4, 2)

        model_grid.addWidget(QLabel("Display name:"), 5, 0)
        self.display_name_input = QLineEdit()
        self.display_name_input.setPlaceholderText("Short name shown in the UI (optional)...")
        self.display_name_input.setMinimumHeight(36)
        self.display_name_input.setToolTip(
            "Short label shown in the status bar and Server tab instead of the\n"
            "full file name (e.g. « Qwen4 35B A3B Uncensored »).\n"
            "Empty = automatic short name from the file name."
        )
        model_grid.addWidget(self.display_name_input, 5, 1, 1, 2)

        layout.addWidget(model_group)

        # === Vision (compression des images) ===
        # Réduit la saturation du contexte : les images envoyées au modèle sont
        # redimensionnées + re-encodées (JPEG) par le proxy avant l'encodage ViT.
        vision_group = QGroupBox("👁️ Vision (images)")
        vision_grid = QGridLayout(vision_group)
        vision_grid.setSpacing(10)
        vision_grid.setContentsMargins(4, 4, 4, 4)
        vision_grid.setColumnStretch(1, 1)

        vision_grid.addWidget(QLabel("Max image size (px):"), 0, 0)
        self.vision_max_side_spin = QSpinBox()
        self.vision_max_side_spin.setRange(0, 8192)
        self.vision_max_side_spin.setSingleStep(64)
        self.vision_max_side_spin.setSuffix(" px")
        self.vision_max_side_spin.setToolTip(
            "Côté maximum (px) des images avant envoi au modèle.\n"
            "Redimensionne les images plus grandes → moins de tokens vision.\n"
            "0 = désactivé (pas de redimensionnement)."
        )
        vision_grid.addWidget(self.vision_max_side_spin, 0, 1)

        vision_grid.addWidget(QLabel("JPEG quality:"), 1, 0)
        self.vision_quality_spin = QSpinBox()
        self.vision_quality_spin.setRange(1, 100)
        self.vision_quality_spin.setSuffix("%")
        self.vision_quality_spin.setToolTip(
            "Qualité JPEG (1-100). Plus bas = image plus petite = moins de tokens.\n"
            "100 = désactivé (pas de re-encodage JPEG, seul le redim. s'applique)."
        )
        vision_grid.addWidget(self.vision_quality_spin, 1, 1)

        layout.addWidget(vision_group)

        # === Performance ===
        perf_group = QGroupBox("⚡ Performance")
        perf_grid = QGridLayout(perf_group)
        perf_grid.setSpacing(8)
        perf_grid.setContentsMargins(10, 16, 10, 10)
        perf_grid.setColumnStretch(1, 1)
        perf_grid.setColumnStretch(3, 1)

        # Row 0
        backend_label = QLabel("Backend:")
        backend_label.setToolTip("GPU backend to use\nVulkan0 = recommended on Strix Halo (fastest)\nROCm0 = HIP/ROCm backend")
        perf_grid.addWidget(backend_label, 0, 0)
        self.backend_combo = QComboBox()
        self.backend_combo.addItem("Vulkan0", "Vulkan0")
        self.backend_combo.addItem("ROCm0", "ROCm0")
        self.backend_combo.setToolTip(
            "GPU backend to use.\n"
            "Click '🔄 Detect' in the GPU/Device group to add all detected\n"
            "devices (Vulkan0, Vulkan1, ROCm0, ...)."
        )
        perf_grid.addWidget(self.backend_combo, 0, 1)

        ctx_label = QLabel("Context:")
        ctx_label.setToolTip("Context size in tokens (-c)\nMemory = context × ~2 MB per token\n32768 = ~8 GB VRAM")
        perf_grid.addWidget(ctx_label, 0, 2)

        # Slider + saisie manuelle pour le contexte
        ctx_widget = QWidget()
        ctx_row = QHBoxLayout(ctx_widget)
        ctx_row.setContentsMargins(0, 0, 0, 0)
        ctx_row.setSpacing(6)

        self.ctx_slider = QSlider(Qt.Horizontal)
        self.ctx_slider.setRange(0, 3)
        self.ctx_slider.setTickPosition(QSlider.TicksBelow)
        self.ctx_slider.setTickInterval(1)
        self.ctx_slider.setFixedWidth(180)
        ctx_row.addWidget(self.ctx_slider)

        self.ctx_input = QLineEdit()
        self.ctx_input.setPlaceholderText("32768")
        self.ctx_input.setFixedWidth(100)
        self.ctx_input.setAlignment(Qt.AlignRight)
        self.ctx_input.setToolTip("Taille du contexte (-c) en tokens\n32k / 64k / 128k / 200k\nOu saisissez une valeur personnalisée")
        ctx_row.addWidget(self.ctx_input)

        ctx_row.addWidget(QLabel("tokens"))
        ctx_row.addStretch()
        perf_grid.addWidget(ctx_widget, 0, 3)

        # Mapping slider ↔ valeurs
        self._ctx_steps = [32768, 65536, 131072, 204800]
        self._ctx_labels = ["32k", "64k", "128k", "200k"]

        def _ctx_slider_changed(pos):
            val = self._ctx_steps[pos]
            self.ctx_input.setText(str(val))

        def _ctx_text_changed():
            txt = self.ctx_input.text().strip()
            if not txt:
                return
            try:
                val = int(txt)
                # Trouver le step le plus proche
                closest = min(range(len(self._ctx_steps)),
                              key=lambda i: abs(self._ctx_steps[i] - val))
                self.ctx_slider.blockSignals(True)
                self.ctx_slider.setValue(closest)
                self.ctx_slider.blockSignals(False)
            except ValueError:
                pass

        self.ctx_slider.valueChanged.connect(_ctx_slider_changed)
        self.ctx_input.textChanged.connect(_ctx_text_changed)

        # Valeur initiale
        self.ctx_slider.setValue(0)  # 32k

        # Row 1
        batch_label = QLabel("Batch:")
        batch_label.setToolTip("Taille du batch pour le traitement des prompts (-b)\nValeur élevée = préremplissage plus rapide")
        perf_grid.addWidget(batch_label, 1, 0)
        self.batch_spin = QSpinBox()
        self.batch_spin.setRange(128, 16384)
        self.batch_spin.setSingleStep(128)
        self.batch_spin.setValue(2048)
        self.batch_spin.setToolTip("Taille de batch (-b) pour le traitement du prompt")
        perf_grid.addWidget(self.batch_spin, 1, 1)

        ubatch_label = QLabel("Ubatch:")
        ubatch_label.setToolTip("Taille du batch physique pour les calculs GPU (-ub)\nGénéralement moitié du batch principal")
        perf_grid.addWidget(ubatch_label, 1, 2)
        self.ubatch_spin = QSpinBox()
        self.ubatch_spin.setRange(64, 16384)
        self.ubatch_spin.setSingleStep(64)
        self.ubatch_spin.setValue(1024)
        self.ubatch_spin.setToolTip("Taille de batch physique GPU (-ub)")
        perf_grid.addWidget(self.ubatch_spin, 1, 3)

        # Row 2
        gpu_layers_label = QLabel("GPU Layers:")
        gpu_layers_label.setToolTip("Number of model layers to offload to GPU (-ngl)\n999 = all layers on GPU")
        perf_grid.addWidget(gpu_layers_label, 2, 0)
        self.gpu_layers_spin = QSpinBox()
        self.gpu_layers_spin.setRange(1, 999)
        self.gpu_layers_spin.setValue(999)
        self.gpu_layers_spin.setToolTip("999 = all layers on GPU\n0 = CPU only\nAdjust if GPU memory is insufficient")
        perf_grid.addWidget(self.gpu_layers_spin, 2, 1)

        self.flash_attn_check = QCheckBox("Flash Attention")
        self.flash_attn_check.setChecked(True)
        self.flash_attn_check.setToolTip("Flash attention memory (-fa)\nReduces context memory usage\nRecommended: enabled")
        perf_grid.addWidget(self.flash_attn_check, 2, 2)

        # Fix cache SWA
        self.no_kv_unified_check = QCheckBox("Fix SWA cache bug")
        self.no_kv_unified_check.setChecked(False)
        self.no_kv_unified_check.setToolTip(
            "Workaround for SWA cache invalidation (--no-kv-unified)\n"
            "ENABLE if llama.cpp shows 'forcing full prompt re-processing'\n"
            "(Qwen 3.x / Gemma 3-4 models on any KV cache type)\n"
            "⚠️ If this doesn't help, try --swa-full in Advanced args\n"
            "   (but --swa-full DOUBLES VRAM and may crash!)"
        )
        perf_grid.addWidget(self.no_kv_unified_check, 3, 2)

        # === Environnement ROCm (env vars, PAS des flags CLI) ===
        # Cases compactes sur la ligne existante → aucune hauteur ajoutée
        self.env_gfx_check = QCheckBox("gfx1151")
        self.env_gfx_check.setChecked(True)
        self.env_gfx_check.setToolTip(
            "Export HSA_OVERRIDE_GFX_VERSION=11.5.1\n"
            "Required for AMD Strix Halo (gfx1151) on HIP/ROCm"
        )
        perf_grid.addWidget(self.env_gfx_check, 3, 0)

        self.env_umem_check = QCheckBox("Unified mem")
        self.env_umem_check.setChecked(True)
        self.env_umem_check.setToolTip(
            "Export GGML_HIP_ENABLE_UNIFIED_MEMORY=1\n"
            "Unified memory pool (HIP)"
        )
        perf_grid.addWidget(self.env_umem_check, 3, 1)

        self.env_ldlib_check = QCheckBox("LD_LIBRARY_PATH")
        self.env_ldlib_check.setChecked(True)
        self.env_ldlib_check.setToolTip(
            "Prepend the ROCmFPX build/bin to LD_LIBRARY_PATH\n"
            "Avoids a soname clash if a Vulkan llama.cpp build is also installed"
        )
        perf_grid.addWidget(self.env_ldlib_check, 3, 3)

        # Parallel dans un sous-layout horizontal
        parallel_widget = QWidget()
        parallel_layout = QHBoxLayout(parallel_widget)
        parallel_layout.setContentsMargins(0, 0, 0, 0)
        parallel_layout.setSpacing(6)
        parallel_layout.addWidget(QLabel("Parallel:"))
        self.parallel_spin = QSpinBox()
        self.parallel_spin.setRange(1, 8)
        self.parallel_spin.setValue(1)
        parallel_layout.addWidget(self.parallel_spin)
        parallel_layout.addStretch()
        perf_grid.addWidget(parallel_widget, 2, 3)

        self.perf_group = perf_group
        layout.addWidget(perf_group)

        # === GPU / Device ===
        gpu_group = QGroupBox("🎮 GPU / Device")
        gpu_outer = QVBoxLayout(gpu_group)
        gpu_outer.setSpacing(8)
        gpu_outer.setContentsMargins(10, 16, 10, 10)

        gpu_layout = QHBoxLayout()
        gpu_layout.setSpacing(10)

        gpu_layout.addWidget(QLabel("Device:"))
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(240)
        self.device_combo.setToolTip(
            "GPU/device to run the model on.\n"
            "Auto = 'Default GPU (new models)' below (or Backend if empty).\n"
            "Click 'Detect' to list the GPUs available on this machine."
        )
        self.device_combo.addItem("Auto (default)", "auto")
        gpu_layout.addWidget(self.device_combo, 1)

        self.detect_devices_btn = QPushButton("🔄 Detect")
        self.detect_devices_btn.setMinimumHeight(32)
        self.detect_devices_btn.setToolTip(
            "Refresh the list of available GPUs via llama-server --list-devices"
        )
        self.detect_devices_btn.clicked.connect(self._detect_devices)
        gpu_layout.addWidget(self.detect_devices_btn, 0)
        gpu_outer.addLayout(gpu_layout)

        # Device par défaut des NOUVEAUX modèles (global, persistant) :
        # un modèle sans réglage explicite démarre dessus (ex. Vulkan1 = Strix,
        # Vulkan0 = RTX 5090 réservée à NInfer). Vide = legacy (Backend).
        default_row = QHBoxLayout()
        default_row.setSpacing(10)
        dd_label = QLabel("Default GPU (new models):")
        dd_label.setToolTip(
            "GPU utilisée par les nouveaux modèles (aucun réglage explicite).\n"
            "Sur cette machine : Vulkan1 = iGPU Strix (124 Go),\n"
            "Vulkan0 = RTX 5090 (réservée à NInfer, ne pas utiliser).\n"
            "Vide = comportement legacy (champ Backend ci-dessus)."
        )
        default_row.addWidget(dd_label)
        self.default_device_combo = QComboBox()
        self.default_device_combo.setMinimumWidth(240)
        self.default_device_combo.setToolTip(
            "GPU par défaut pour les nouveaux modèles (global, pas par modèle).\n"
            "Vide = comportement legacy (Backend)."
        )
        self.default_device_combo.addItem("— use Backend (legacy) —", "")
        default_row.addWidget(self.default_device_combo, 1)
        gpu_outer.addLayout(default_row)

        self.gpu_group = gpu_group
        layout.addWidget(gpu_group)

        # === Multi-GPU Split (eGPU + iGPU) ===
        split_group = QGroupBox("🔀 Multi-GPU Split (eGPU + iGPU)")
        split_grid = QGridLayout(split_group)
        split_grid.setSpacing(8)
        split_grid.setContentsMargins(10, 16, 10, 10)
        split_grid.setColumnStretch(1, 1)
        split_grid.setColumnStretch(3, 1)

        split_grid.addWidget(QLabel("Devices:"), 0, 0)
        self.devices_input = QLineEdit()
        self.devices_input.setPlaceholderText("e.g. ROCm0,Vulkan0 (fast card first)")
        self.devices_input.setToolTip(
            "Liste des devices séparés par des virgules pour répartir les couches\n"
            "(carte rapide/eGPU en premier, iGPU en second).\n"
            "Vide = un seul device (celui du champ Device ci-dessus)."
        )
        split_grid.addWidget(self.devices_input, 0, 1)

        split_grid.addWidget(QLabel("Split mode:"), 0, 2)
        self.split_mode_combo = QComboBox()
        self.split_mode_combo.addItem("layer (pipeline)", "layer")
        self.split_mode_combo.addItem("row (tensor parallel)", "row")
        self.split_mode_combo.addItem("none", "none")
        self.split_mode_combo.setToolTip(
            "layer = chaque couche sur un seul GPU (recommandé sur eGPU/OCuLink).\n"
            "row = tensor parallelism (à éviter sur eGPU : trop de transferts PCIe)."
        )
        split_grid.addWidget(self.split_mode_combo, 0, 3)

        split_grid.addWidget(QLabel("Tensor split:"), 1, 0)
        self.tensor_split_input = QLineEdit()
        self.tensor_split_input.setPlaceholderText("e.g. 1.0,0.5")
        self.tensor_split_input.setToolTip(
            "Proportion de travail par device (--tensor-split).\n"
            "Pour layer split : proportion de couches sur chaque GPU.\n"
            "Vide = répartition automatique selon la VRAM."
        )
        split_grid.addWidget(self.tensor_split_input, 1, 1)

        split_grid.addWidget(QLabel("Main GPU:"), 1, 2)
        self.main_gpu_spin = QSpinBox()
        self.main_gpu_spin.setRange(0, 8)
        self.main_gpu_spin.setValue(0)
        self.main_gpu_spin.setToolTip("Index du GPU principal (embeddings/output) — 0 par défaut.")
        split_grid.addWidget(self.main_gpu_spin, 1, 3)

        split_grid.addWidget(QLabel("Vision device:"), 2, 0)
        self.mmproj_device_input = QLineEdit()
        self.mmproj_device_input.setPlaceholderText("e.g. Vulkan0 (iGPU Strix)")
        self.mmproj_device_input.setToolTip(
            "Device pour l'encodeur vision mmproj (MTMD_BACKEND_DEVICE).\n"
            "Vide = automatique : en multi-GPU, le DERNIER device de la liste\n"
            "Devices ci-dessus (l'iGPU) ; sinon le 1er device GPU.\n"
            "La vision n'a pas besoin de vitesse : mets-la sur l'iGPU pour\n"
            "libérer la VRAM de la carte rapide (contexte)."
        )
        split_grid.addWidget(self.mmproj_device_input, 2, 1)
        self.devices_input.textChanged.connect(self._update_mmproj_placeholder)
        self._update_mmproj_placeholder()

        self.mem_btn = QPushButton("📊 Memory (per device)")
        self.mem_btn.setMinimumHeight(30)
        self.mem_btn.setToolTip(
            "Affiche la RAM disponible : système (iGPU unifié), NVIDIA (nvidia-smi),\n"
            "AMD (rocm-smi) et iGPU (radeontop)."
        )
        self.mem_btn.clicked.connect(self._show_gpu_memory)
        split_grid.addWidget(self.mem_btn, 3, 0, 1, 2)

        self.split_group = split_group
        layout.addWidget(split_group)

        # === Cache ===
        cache_group = QGroupBox("💾 K/V Cache")
        cache_grid = QHBoxLayout(cache_group)
        cache_grid.setSpacing(12)
        cache_grid.setContentsMargins(10, 16, 10, 10)

        cache_grid.addWidget(QLabel("Cache K:"))
        self.cache_k_combo = QComboBox()
        kv_cache_types = [
            "f32", "f16", "bf16",
            "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1",
            "q4_0_rocmfp4", "q4_0_rocmfp4_fast",
            "q3_0_rocmfpx", "q6_0_rocmfpx", "q8_0_rocmfpx",
            "turbo3", "turbo4",
        ]
        self.cache_k_combo.addItems(kv_cache_types)
        self.cache_k_combo.setCurrentText("q8_0")
        self.cache_k_combo.setFixedWidth(140)
        cache_grid.addWidget(self.cache_k_combo)

        cache_grid.addSpacing(20)

        cache_grid.addWidget(QLabel("Cache V:"))
        self.cache_v_combo = QComboBox()
        self.cache_v_combo.addItems(kv_cache_types)
        self.cache_v_combo.setCurrentText("q8_0")
        self.cache_v_combo.setFixedWidth(140)
        cache_grid.addWidget(self.cache_v_combo)

        cache_grid.addStretch()

        self.cache_group = cache_group
        layout.addWidget(cache_group)

        # === MTP Speculative Decoding ===
        mtp_group = QGroupBox("🚀 MTP Speculative Decoding")
        mtp_layout = QVBoxLayout(mtp_group)
        mtp_layout.setSpacing(8)
        mtp_layout.setContentsMargins(10, 16, 10, 10)

        mtp_top_row = QHBoxLayout()
        mtp_top_row.setSpacing(8)

        self.mtp_check = QCheckBox("Enable MTP")
        mtp_top_row.addWidget(self.mtp_check)

        mtp_top_row.addSpacing(12)
        mtp_top_row.addWidget(QLabel("n-max:"))
        self.mtp_nmax_spin = QSpinBox()
        self.mtp_nmax_spin.setRange(1, 9999)
        self.mtp_nmax_spin.setValue(4)
        self.mtp_nmax_spin.setFixedWidth(70)
        mtp_top_row.addWidget(self.mtp_nmax_spin)

        mtp_top_row.addSpacing(12)
        mtp_top_row.addWidget(QLabel("p-min:"))
        self.mtp_pmin_spin = QSpinBox()
        self.mtp_pmin_spin.setRange(5, 100)
        self.mtp_pmin_spin.setValue(55)
        self.mtp_pmin_spin.setSuffix("%")
        self.mtp_pmin_spin.setFixedWidth(70)
        mtp_top_row.addWidget(self.mtp_pmin_spin)

        mtp_top_row.addSpacing(12)
        mtp_top_row.addWidget(QLabel("p-split:"))
        self.mtp_psplit_spin = QSpinBox()
        self.mtp_psplit_spin.setRange(1, 100)
        self.mtp_psplit_spin.setValue(10)
        self.mtp_psplit_spin.setSuffix("%")
        self.mtp_psplit_spin.setFixedWidth(70)
        mtp_top_row.addWidget(self.mtp_psplit_spin)

        mtp_top_row.addSpacing(12)
        self.mtp_ngram_check = QCheckBox("n-gram")
        self.mtp_ngram_check.setToolTip(
            "Ajoute le décodage spéculatif n-gram par-dessus le MTP\n"
            "(--spec-type draft-mtp,ngram-mod).\n"
            "+72 à +140 % sur la génération de code, ~-1 % sur la prose."
        )
        mtp_top_row.addWidget(self.mtp_ngram_check)

        mtp_top_row.addStretch()

        mtp_layout.addLayout(mtp_top_row)
        self.mtp_group = mtp_group
        layout.addWidget(mtp_group)

        # === NInfer (RTX 5090) ===
        ninfer_group = QGroupBox("🖥️ NInfer")
        ninfer_grid = QGridLayout(ninfer_group)
        ninfer_grid.setSpacing(8)
        ninfer_grid.setContentsMargins(10, 16, 10, 10)
        ninfer_grid.setColumnStretch(1, 1)
        ninfer_grid.setColumnStretch(3, 1)

        ninfer_grid.addWidget(QLabel("Max context:"), 0, 0)
        self.ninfer_ctx_input = QLineEdit()
        self.ninfer_ctx_input.setPlaceholderText("16384")
        self.ninfer_ctx_input.setToolTip(
            "Per-sequence logical context ceiling (--max-context)"
        )
        ninfer_grid.addWidget(self.ninfer_ctx_input, 0, 1)

        ninfer_grid.addWidget(QLabel("KV capacity:"), 0, 2)
        self.ninfer_kv_capacity_input = QLineEdit()
        self.ninfer_kv_capacity_input.setPlaceholderText("auto")
        self.ninfer_kv_capacity_input.setToolTip(
            "Shared KV pool size: 'auto' or a token count (--kv-capacity)"
        )
        ninfer_grid.addWidget(self.ninfer_kv_capacity_input, 0, 3)

        ninfer_grid.addWidget(QLabel("KV dtype:"), 1, 0)
        self.ninfer_kv_dtype_combo = QComboBox()
        self.ninfer_kv_dtype_combo.addItems(["bf16", "int8"])
        ninfer_grid.addWidget(self.ninfer_kv_dtype_combo, 1, 1)

        ninfer_grid.addWidget(QLabel("Concurrency:"), 1, 2)
        self.ninfer_concurrency_spin = QSpinBox()
        self.ninfer_concurrency_spin.setRange(1, 8)
        self.ninfer_concurrency_spin.setValue(2)
        ninfer_grid.addWidget(self.ninfer_concurrency_spin, 1, 3)

        ninfer_grid.addWidget(QLabel("Spec type:"), 2, 0)
        self.ninfer_spec_combo = QComboBox()
        self.ninfer_spec_combo.addItem("MTP", "mtp")
        self.ninfer_spec_combo.addItem("DFlash (35B-A3B)", "dflash")
        self.ninfer_spec_combo.addItem("DFlash2 (Qwen3.8-27B)", "dflash2")
        ninfer_grid.addWidget(self.ninfer_spec_combo, 2, 1)

        ninfer_grid.addWidget(QLabel("Draft tokens:"), 2, 2)
        self.ninfer_draft_spin = QSpinBox()
        self.ninfer_draft_spin.setRange(0, 15)
        self.ninfer_draft_spin.setValue(3)
        self.ninfer_draft_spin.setToolTip("0 = speculative decoding disabled")
        ninfer_grid.addWidget(self.ninfer_draft_spin, 2, 3)

        self.ninfer_lmhead_check = QCheckBox("Optimized proposal head (--lm-head-draft)")
        self.ninfer_lmhead_check.setChecked(True)
        ninfer_grid.addWidget(self.ninfer_lmhead_check, 3, 0, 1, 2)

        self.ninfer_vision_check = QCheckBox("Vision / multimodal (--vision)")
        self.ninfer_vision_check.setChecked(False)
        self.ninfer_vision_check.toggled.connect(self._on_ninfer_vision_toggled)
        ninfer_grid.addWidget(self.ninfer_vision_check, 3, 2, 1, 2)

        ninfer_grid.addWidget(QLabel("Model ID:"), 4, 0)
        self.ninfer_model_id_input = QLineEdit()
        self.ninfer_model_id_input.setPlaceholderText("qwen3.8-27b (natif)")
        self.ninfer_model_id_input.setToolTip(
            "Alias public du modèle (--model-id).\n"
            "Vide = identité native de l'artefact (qwen3.8-27b)."
        )
        ninfer_grid.addWidget(self.ninfer_model_id_input, 4, 1, 1, 3)

        ninfer_grid.addWidget(QLabel("Engine:"), 5, 0)
        self.ninfer_variant_combo = QComboBox()
        self.ninfer_variant_combo.addItem("RTX 5090 (sm_120a)", "5090")
        self.ninfer_variant_combo.addItem("RTX 3090 (sm_86)", "3090")
        self.ninfer_variant_combo.addItem("nicefox (co-l, sm_120a)", "nicefox")
        self.ninfer_variant_combo.setToolTip(
            "Moteur CUDA à utiliser : ninfer-5090 (Blackwell) ou ninfer-3090 (Ampere).\n"
            "Chaque variante utilise son propre binaire ~/ninfer-<variant>/build/apps/ninfer-serve.\n"
            "nicefox = fork co-l/ninfer (archi state-slots, DFlash2, NVFP4)."
        )
        self.ninfer_variant_combo.currentIndexChanged.connect(self._on_ninfer_variant_changed)
        ninfer_grid.addWidget(self.ninfer_variant_combo, 5, 1, 1, 3)

        ninfer_grid.addWidget(QLabel("Binary (fork):"), 6, 0)
        self.ninfer_binary_input = QLineEdit()
        self.ninfer_binary_input.setPlaceholderText(
            "auto → ~/ninfer-5090/build/apps/ninfer-serve (ou ~/ninfer-gzenz/...)"
        )
        self.ninfer_binary_input.setToolTip(
            "Chemin du binaire ninfer-serve à utiliser pour CE modèle.\n"
            "Vide = variante (~/ninfer-<variant>/build/apps/ninfer-serve).\n"
            "Ex. fork contexte étendu : ~/ninfer-gzenz/build/apps/ninfer-serve\n"
            "Ex. fork nicefox (state-slots/DFlash2) : ~/ninfer-nicefox/build/apps/ninfer-serve"
        )
        ninfer_grid.addWidget(self.ninfer_binary_input, 6, 1, 1, 3)

        ninfer_grid.addWidget(QLabel("YaRN factor:"), 7, 0)
        self.ninfer_rope_factor_input = QLineEdit()
        self.ninfer_rope_factor_input.setPlaceholderText("0 (off) → ex. 2.12")
        self.ninfer_rope_factor_input.setToolTip(
            "--rope-scaling-factor (1.0–32.0, 1.0 = désactivé).\n"
            "Étend le contexte natif 262144 par le facteur :\n"
            "  2.12 → ~555k (max vision), 1.95 → ~512k, 2.30 → 600k sans vision."
        )
        ninfer_grid.addWidget(self.ninfer_rope_factor_input, 7, 1)
        ninfer_grid.addWidget(QLabel("YaRN orig ctx:"), 7, 2)
        self.ninfer_rope_orig_ctx_input = QLineEdit()
        self.ninfer_rope_orig_ctx_input.setPlaceholderText("262144")
        self.ninfer_rope_orig_ctx_input.setToolTip(
            "--rope-scaling-original-context (seuil de rampe YaRN, défaut 262144)."
        )
        ninfer_grid.addWidget(self.ninfer_rope_orig_ctx_input, 7, 3)

        ninfer_grid.addWidget(QLabel("Host-KV MiB:"), 8, 0)
        self.ninfer_host_kv_input = QLineEdit()
        self.ninfer_host_kv_input.setPlaceholderText("0 → ex. 36864")
        self.ninfer_host_kv_input.setToolTip(
            "--host-kv-mib : RAM système réservée au parking du KV sous pression\n"
            "(fork gzenz ; 36864 = 36 Go, nécessaire pour 555k + vision)."
        )
        ninfer_grid.addWidget(self.ninfer_host_kv_input, 8, 1)
        ninfer_grid.addWidget(QLabel("Default max tokens:"), 8, 2)
        self.ninfer_default_max_tokens_input = QLineEdit()
        self.ninfer_default_max_tokens_input.setPlaceholderText("0 → ex. 131072")
        self.ninfer_default_max_tokens_input.setToolTip(
            "--default-max-tokens : plafond de sortie par requête (0 = défaut moteur)."
        )
        ninfer_grid.addWidget(self.ninfer_default_max_tokens_input, 8, 3)

        self.ninfer_tolerant_check = QCheckBox("Tolerant tool-calls (--tolerant-tool-calls)")
        self.ninfer_tolerant_check.setChecked(False)
        ninfer_grid.addWidget(self.ninfer_tolerant_check, 9, 0, 1, 2)

        self.ninfer_preserve_thinking_check = QCheckBox("Preserve thinking (--preserve-thinking)")
        self.ninfer_preserve_thinking_check.setChecked(False)
        ninfer_grid.addWidget(self.ninfer_preserve_thinking_check, 9, 2, 1, 2)

        ninfer_grid.addWidget(QLabel("Device state slots:"), 10, 0)
        self.ninfer_device_state_slots_input = QLineEdit()
        self.ninfer_device_state_slots_input.setPlaceholderText("0 (auto) → ex. 2")
        self.ninfer_device_state_slots_input.setToolTip(
            "--device-state-slots : checkpoints KV résidents device au-delà des "
            "lanes actives (fork nicefox / co-l). 0 = défaut moteur."
        )
        ninfer_grid.addWidget(self.ninfer_device_state_slots_input, 10, 1)
        ninfer_grid.addWidget(QLabel("Host state slots:"), 10, 2)
        self.ninfer_host_state_slots_input = QLineEdit()
        self.ninfer_host_state_slots_input.setPlaceholderText("0 (auto) → ex. 8")
        self.ninfer_host_state_slots_input.setToolTip(
            "--host-state-slots : slots de parking continuations en RAM "
            "(fork nicefox / co-l). 0 = défaut moteur (8)."
        )
        ninfer_grid.addWidget(self.ninfer_host_state_slots_input, 10, 3)

        ninfer_grid.addWidget(QLabel("Max pending reqs:"), 11, 0)
        self.ninfer_max_pending_input = QLineEdit()
        self.ninfer_max_pending_input.setPlaceholderText("0 (auto) → ex. 16")
        self.ninfer_max_pending_input.setToolTip(
            "--max-pending-requests : file d'attente d'admission bornée (fork nicefox)."
        )
        ninfer_grid.addWidget(self.ninfer_max_pending_input, 11, 1)
        ninfer_grid.addWidget(QLabel("Max private cont."), 11, 2)
        self.ninfer_max_private_input = QLineEdit()
        self.ninfer_max_private_input.setPlaceholderText("0 (auto) → ex. 128")
        self.ninfer_max_private_input.setToolTip(
            "--max-private-continuations : continuations privées par agent (fork nicefox)."
        )
        ninfer_grid.addWidget(self.ninfer_max_private_input, 11, 3)

        ninfer_grid.addWidget(QLabel("Max shared prefixes:"), 12, 0)
        self.ninfer_max_shared_input = QLineEdit()
        self.ninfer_max_shared_input.setPlaceholderText("0 (auto) → ex. 64")
        self.ninfer_max_shared_input.setToolTip(
            "--max-shared-prefixes : préfixes partagés réutilisables (fork nicefox)."
        )
        ninfer_grid.addWidget(self.ninfer_max_shared_input, 12, 1)
        ninfer_grid.addWidget(QLabel("Pending timeout (ms):"), 12, 2)
        self.ninfer_pending_timeout_input = QLineEdit()
        self.ninfer_pending_timeout_input.setPlaceholderText("0 (auto) → ex. 120000")
        self.ninfer_pending_timeout_input.setToolTip(
            "--pending-timeout-ms : délai max d'admission avant 503 request_queue_timeout\n"
            "(défaut moteur 30000). L'augmenter (ex. 120000) si les gros prompts /\n"
            "évictions KV host (21-53 s) dépassent 30 s → évite 'no stream response'."
        )
        ninfer_grid.addWidget(self.ninfer_pending_timeout_input, 12, 3)

        ninfer_grid.addWidget(QLabel("Thinking budget:"), 13, 0)
        self.ninfer_thinking_budget_input = QLineEdit()
        self.ninfer_thinking_budget_input.setPlaceholderText("0 (off) → ex. 16384")
        self.ninfer_thinking_budget_input.setToolTip(
            "--default-thinking-budget : plafond du budget de réflexion par défaut\n"
            "(0 = budget natif du modèle). Swift 1.5 : 16384 (carte du modèle)."
        )
        ninfer_grid.addWidget(self.ninfer_thinking_budget_input, 13, 1)
        ninfer_grid.addWidget(QLabel("Prefill chunk:"), 13, 2)
        self.ninfer_prefill_chunk_input = QLineEdit()
        self.ninfer_prefill_chunk_input.setPlaceholderText("0 (auto) → ex. 4096")
        self.ninfer_prefill_chunk_input.setToolTip(
            "--prefill-chunk : taille des blocs de prétraitement du prompt (défaut moteur 1024).\n"
            "4096 = préfill plus rapide sur les gros prompts (profil Swift 1.5)."
        )
        ninfer_grid.addWidget(self.ninfer_prefill_chunk_input, 13, 3)

        ninfer_grid.addWidget(QLabel("Media cache MiB:"), 14, 0)
        self.ninfer_media_cache_input = QLineEdit()
        self.ninfer_media_cache_input.setPlaceholderText("0 = défaut moteur (1024 MiB)")
        self.ninfer_media_cache_input.setToolTip(
            "--media-cache-mib : cache des images retraitées (vision), en RAM système.\n"
            "0 (recommandé) = défaut moteur 1024 MiB.\n"
            "À réduire (ex. 256) si la RAM système est serrée ;\n"
            "valeur 0 = réutilisation des médias désactivée."
        )
        ninfer_grid.addWidget(self.ninfer_media_cache_input, 14, 1)
        ninfer_grid.addWidget(QLabel("Media live MiB:"), 14, 2)
        self.ninfer_media_live_input = QLineEdit()
        self.ninfer_media_live_input.setPlaceholderText("0 = défaut moteur (2048 MiB)")
        self.ninfer_media_live_input.setToolTip(
            "--media-live-mib : borne la mémoire des images en cours (payloads BF16),\n"
            "en RAM système.\n"
            "0 (recommandé) = défaut moteur 2048 MiB, dimensionné pour la taille\n"
            "d'image MAXIMALE supportée.\n"
            "⚠️ Trop petit → le serveur refuse de démarrer :\n"
            "   « media live-byte capacity cannot hold the maximum supported\n"
            "     Vision prompt ». À ne réduire que si la RAM système est serrée."
        )
        ninfer_grid.addWidget(self.ninfer_media_live_input, 14, 3)

        ninfer_grid.addWidget(QLabel("End in thinking:"), 15, 0)
        self.ninfer_end_thinking_combo = QComboBox()
        self.ninfer_end_thinking_combo.addItem("Engine default (refuse)", "")
        self.ninfer_end_thinking_combo.addItem("refuse", "refuse")
        self.ninfer_end_thinking_combo.addItem("allow", "allow")
        self.ninfer_end_thinking_combo.setToolTip(
            "--end-in-thinking : un tour peut-il se terminer (ou ouvrir un appel\n"
            "d'outil) alors que sa réflexion est encore ouverte ?\n"
            "refuse (défaut moteur) empêche le cas ; allow garde la distribution\n"
            "du modèle et rend utile la récupération d'appels coincés dans une\n"
            "thinking non fermée (--tolerant-tool-calls). Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_end_thinking_combo, 15, 1)

        ninfer_grid.addWidget(QLabel("Claude Code prompt:"), 15, 2)
        self.ninfer_claude_prompt_combo = QComboBox()
        self.ninfer_claude_prompt_combo.addItem("Engine default (as-sent)", "")
        self.ninfer_claude_prompt_combo.addItem("as-sent", "as-sent")
        self.ninfer_claude_prompt_combo.addItem("local", "local")
        self.ninfer_claude_prompt_combo.setToolTip(
            "--claude-code-prompt : réécrit le prompt système de Claude Code\n"
            "pour un modèle local (local) ou le laisse tel quel (as-sent).\n"
            "API Anthropic Messages uniquement. Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_claude_prompt_combo, 15, 3)

        self.ninfer_restore_reasoning_check = QCheckBox(
            "Restore tool reasoning (--restore-tool-reasoning)"
        )
        self.ninfer_restore_reasoning_check.setChecked(False)
        self.ninfer_restore_reasoning_check.setToolTip(
            "Rend au message assistant d'un tool call (Chat Completions) la\n"
            "réflexion que le serveur a générée pour lui : l'historique rendu\n"
            "redevient identique aux tokens générés, donc le tour suivant repart\n"
            "du cache de préfixe au lieu de tout re-préfiller. Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_restore_reasoning_check, 16, 0, 1, 2)

        ninfer_grid.addWidget(QLabel("Cache tool holds (s):"), 16, 2)
        self.ninfer_cache_tool_hold_input = QLineEdit()
        self.ninfer_cache_tool_hold_input.setPlaceholderText("0 (off) → ex. 30")
        self.ninfer_cache_tool_hold_input.setToolTip(
            "--cache-tool-hold-secs : après une réponse finissant par un tool call,\n"
            "garde ~N s l'état dont le tour suivant repart (0 = off).\n"
            "Qwen3.5 uniquement : Qwen3.8-Flash-Next refuse une valeur non nulle.\n"
            "Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_cache_tool_hold_input, 16, 3)

        ninfer_grid.addWidget(QLabel("Prefix cache file:"), 17, 0)
        self.ninfer_prefix_cache_input = QLineEdit()
        self.ninfer_prefix_cache_input.setPlaceholderText(
            "vide (RAM seule) → ex. ~/.cache/rocmfp4-manager/prefix-cache/model.bin"
        )
        self.ninfer_prefix_cache_input.setToolTip(
            "--prefix-cache-file : sauvegarde le tier Host du cache de préfixe à\n"
            "l'arrêt et le restaure au démarrage (démarrage à chaud).\n"
            "Un fichier d'un autre artefact / format KV / build est ignoré.\n"
            "Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_prefix_cache_input, 17, 1, 1, 3)

        ninfer_grid.addWidget(QLabel("Prefix cache save (min):"), 18, 0)
        self.ninfer_prefix_save_input = QLineEdit()
        self.ninfer_prefix_save_input.setPlaceholderText("0 (arrêt) → ex. 30")
        self.ninfer_prefix_save_input.setToolTip(
            "--prefix-cache-save-mins : réécrit le fichier toutes les N minutes\n"
            "(15-60 conseillé : chaque sauvegarde réécrit tout le fichier).\n"
            "Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_prefix_save_input, 18, 1)
        ninfer_grid.addWidget(QLabel("Cache next-turn (ms):"), 18, 2)
        self.ninfer_cache_next_turn_input = QLineEdit()
        self.ninfer_cache_next_turn_input.setPlaceholderText("0 (off) → ex. 150")
        self.ninfer_cache_next_turn_input.setToolTip(
            "--cache-next-turn-ms : après une réponse terminée, préfill en tâche de\n"
            "fond l'historique du tour suivant (0 = off ; défaut moteur 150, mais 0\n"
            "pour Qwen3.8-Flash-Next). Coûte du GPU si aucun tour ne suit. Infernix."
        )
        ninfer_grid.addWidget(self.ninfer_cache_next_turn_input, 18, 3)

        ninfer_grid.addWidget(QLabel("Host context MiB:"), 19, 0)
        self.ninfer_host_context_input = QLineEdit()
        self.ninfer_host_context_input.setPlaceholderText("0 (auto) → ex. 16384")
        self.ninfer_host_context_input.setToolTip(
            "--host-context-mib : pool RAM pinnée du cache de préfixe (snapshots\n"
            "116 Mo + blocs KV), prise sur la RAM des experts.\n"
            "0 = défaut moteur (8192). Infernix (nicefox utilise --host-kv-mib)."
        )
        ninfer_grid.addWidget(self.ninfer_host_context_input, 19, 1)

        self.ninfer_draft_auto_check = QCheckBox(
            "Draft tokens auto (--draft-tokens auto)"
        )
        self.ninfer_draft_auto_check.setChecked(False)
        self.ninfer_draft_auto_check.setToolTip(
            "Largeur de vérification adaptative (MTP « adaptive-mtp », DFlash /\n"
            "DFlash2) au lieu d'un nombre fixe de drafts. Ignore le champ\n"
            "« Draft tokens ». Infernix ≥ 2026-10-31."
        )
        ninfer_grid.addWidget(self.ninfer_draft_auto_check, 19, 2, 1, 2)

        self.ninfer_group = ninfer_group
        layout.addWidget(ninfer_group)



        # === Halogen (halogen-flash-server, conteneur) ===
        halogen_group = QGroupBox("🔥 Halogen (halogen-flash-server, container)")
        halogen_grid = QGridLayout(halogen_group)
        halogen_grid.setSpacing(8)
        halogen_grid.setContentsMargins(10, 16, 10, 10)
        halogen_grid.setColumnStretch(1, 1)

        halogen_grid.addWidget(QLabel("Image:"), 0, 0)
        self.halogen_image_input = QLineEdit()
        self.halogen_image_input.setPlaceholderText(
            "ghcr.io/peonist-ai/halogen-flash-server:0.20.7"
        )
        self.halogen_image_input.setToolTip(
            "Image du conteneur. Vide = image par défaut."
        )
        halogen_grid.addWidget(self.halogen_image_input, 0, 1)

        self.halogen_vision_check = QCheckBox("Vision tower (HALOGEN_VISION_TOWER=1)")
        self.halogen_vision_check.setChecked(False)
        self.halogen_vision_check.setToolTip(
            "Active la lecture d'images : cherche la vision tower à côté des poids.\n"
            "OFF par défaut (texte seul)."
        )
        halogen_grid.addWidget(self.halogen_vision_check, 1, 0, 1, 2)

        halogen_grid.addWidget(QLabel("Context:"), 2, 0)
        self.halogen_ctx_input = QLineEdit()
        self.halogen_ctx_input.setPlaceholderText("65536")
        self.halogen_ctx_input.setToolTip("HALOGEN_CTX — contexte max par requête (multiple de 256, le manager arrondit automatiquement).")
        halogen_grid.addWidget(self.halogen_ctx_input, 2, 1)

        halogen_grid.addWidget(QLabel("KV pool:"), 3, 0)
        self.halogen_pool_input = QLineEdit()
        self.halogen_pool_input.setPlaceholderText("65536")
        self.halogen_pool_input.setToolTip(
            "HALOGEN_KV_POOL_POSITIONS — positions résidentes (mémoire).\n"
            "Multiple de 256, doit rester ≥ contexte (le manager arrondit).\n"
            "65536 = 1 conversation 64k (~4,5 Go, budget machine)."
        )
        halogen_grid.addWidget(self.halogen_pool_input, 3, 1)

        halogen_grid.addWidget(QLabel("Max tok:"), 4, 0)
        self.halogen_max_tok_input = QLineEdit()
        self.halogen_max_tok_input.setPlaceholderText("32768")
        self.halogen_max_tok_input.setToolTip(
            "HALOGEN_MAX_TOK — plus gros appel de prefill en une fois.\n"
            "32768 = arène ~16,7 Go ; 16384 = ~8,4 Go (prefill ~8 % plus\n"
            "lent, réponses identiques). À baisser si le moteur signale\n"
            "« internal sizing error in the per-forward arena » (ex. pool 131k)."
        )
        halogen_grid.addWidget(self.halogen_max_tok_input, 4, 1)

        halogen_grid.addWidget(QLabel("KV slots:"), 5, 0)
        self.halogen_slots_spin = QSpinBox()
        self.halogen_slots_spin.setRange(1, 8)
        self.halogen_slots_spin.setValue(1)
        self.halogen_slots_spin.setFixedWidth(80)
        self.halogen_slots_spin.setToolTip(
            "HALOGEN_KV_SLOTS — nombre de requêtes servies en parallèle.\n"
            "Le pool KV est partagé : 2 slots = 2 conversations, mais moitié\n"
            "contexte par requête (262144 → 131072 chacune). Utile pour un\n"
            "agent qui lance plusieurs tâches auxiliaires en même temps."
        )
        halogen_grid.addWidget(self.halogen_slots_spin, 5, 1)

        self.halogen_pin_check = QCheckBox("Pin weights (HALOGEN_FLASH_PIN_TRUNK=1)")
        self.halogen_pin_check.setChecked(False)
        self.halogen_pin_check.setToolTip(
            "Verrouille les poids en RAM (décode rapide, comme les benchs publiés).\n"
            "NÉCESSITE ~82 Go de RAM libre (poids 65,6 Go + marge 16 Go).\n"
            "OFF (défaut machine) : poids lus via le cache disque, le serveur "
            "démarge même avec NInfer en cours, mais le décode ralentit sous "
            "pression mémoire."
        )
        halogen_grid.addWidget(self.halogen_pin_check, 6, 0, 1, 2)

        self.halogen_info_label = QLabel(
            "Checkpoint .hgn détecté → lancement via podman.\n"
            "Pré-réglages machine : ctx 65536, KV pool 65536 (1 conversation),\n"
            "1 slot — budget validé (Strix 124 Go, GTT 105 Go).\n"
            "KV slots = requêtes parallèles ; le pool est partagé entre elles.\n"
            "Sert /v1/chat/completions ET /v1/responses nativement (pas d'adaptateur)."
        )
        self.halogen_info_label.setStyleSheet("font-size: 11px; color: #888;")
        self.halogen_info_label.setWordWrap(True)
        halogen_grid.addWidget(self.halogen_info_label, 7, 0, 1, 2)

        self.halogen_group = halogen_group
        layout.addWidget(halogen_group)

        # === Advanced arguments ===
        adv_group = QGroupBox("Advanced arguments (optional)")
        adv_layout = QVBoxLayout(adv_group)
        self.adv_args_input = QLineEdit()
        self.adv_args_input.setPlaceholderText("e.g. --no-mmap --cont-batching ...")
        adv_layout.addWidget(self.adv_args_input)

        # Label pour indiquer si les args sont spécifiques au modèle
        self.adv_args_label = QLabel("")
        self.adv_args_label.setStyleSheet("font-size: 11px; color: #888;")
        adv_layout.addWidget(self.adv_args_label)
        layout.addWidget(adv_group)

        # === Boutons ===
        btn_layout = QHBoxLayout()
        self.save_btn = QPushButton(" Save configuration")
        self.save_btn.setIcon(QIcon(str(ASSETS_DIR / "save.png")))
        self.save_btn.setIconSize(QSize(20, 20))
        self.save_btn.setMinimumHeight(38)
        self.save_btn.clicked.connect(self._save_config)
        btn_layout.addWidget(self.save_btn)

        self.reset_btn = QPushButton(" Reset")
        self.reset_btn.setIcon(QIcon(str(ASSETS_DIR / "reset.png")))
        self.reset_btn.setIconSize(QSize(20, 20))
        self.reset_btn.setMinimumHeight(38)
        self.reset_btn.clicked.connect(self._reset_config)
        btn_layout.addWidget(self.reset_btn)

        self.copy_btn = QPushButton(" Copier params")
        self.copy_btn.setIcon(QIcon(str(ASSETS_DIR / "copier.png")))
        self.copy_btn.setIconSize(QSize(20, 20))
        self.copy_btn.setMinimumHeight(38)
        self.copy_btn.setToolTip("Copie les paramètres batch/ubatch/cache/MTP/flash attn/advanced args en ligne de commande")
        self.copy_btn.clicked.connect(self._copy_params)
        btn_layout.addWidget(self.copy_btn)

        btn_layout.addStretch()
        layout.addLayout(btn_layout)
        layout.addStretch()

    def _current_is_ninfer(self) -> bool:
        """True si le modèle courant est un artefact NInfer (.ninfer / .infernix)."""
        return self.config.is_ninfer_model(self.model_path_input.text().strip())

    def _current_is_halogen(self) -> bool:
        """True si le modèle courant est un checkpoint Halogen (.hgn / poids)."""
        return self.config.is_halogen_model(self.model_path_input.text().strip())

    @staticmethod
    def _parse_int(text: str, default: int) -> int:
        """Parse un entier d'un champ texte, avec repli sur ``default``."""
        try:
            return int(str(text).strip())
        except (ValueError, TypeError):
            return default

    def _apply_ninfer_mode(self):
        """Affiche/masque les groupes selon le serveur (NInfer / Halogen / llama).

        En mode NInfer ou Halogen, les réglages llama-server/ROCm (backend
        Vulkan/HIP, K/V cache, MTP, multi-GPU, env ROCm) n'ont pas de sens
        → masqués. Le groupe du moteur alternatif correspondant est affiché.
        """
        is_ninfer = self._current_is_ninfer()
        is_halogen = self._current_is_halogen()
        is_special = is_ninfer or is_halogen
        for g in (self.perf_group, self.gpu_group, self.split_group,
                  self.cache_group, self.mtp_group):
            g.setVisible(not is_special)
        self.ninfer_group.setVisible(is_ninfer)
        self.halogen_group.setVisible(is_halogen)

    def _load_ninfer_fields(self):
        """Charge les réglages NInfer (RTX 5090/3090) depuis le modèle courant."""
        model_path = self.model_path_input.text().strip()
        g = lambda k, d: self.config.get_model_setting(model_path, k, d)
        variant = g("ninfer_variant", "5090")
        idx = self.ninfer_variant_combo.findData(variant)
        if idx >= 0:
            self.ninfer_variant_combo.setCurrentIndex(idx)
        self._refresh_ninfer_group_title()
        self._rebuild_ninfer_kv_dtype_combo()
        self.ninfer_ctx_input.setText(str(int(g("context_size", 32768))))
        self.ninfer_kv_capacity_input.setText(str(g("ninfer_kv_capacity", "auto")))
        kv_dtype = g("ninfer_kv_dtype", "bf16")
        idx = self.ninfer_kv_dtype_combo.findText(kv_dtype)
        if idx >= 0:
            self.ninfer_kv_dtype_combo.setCurrentIndex(idx)
        self.ninfer_concurrency_spin.setValue(int(g("ninfer_max_concurrency", 2)))
        spec = g("ninfer_spec", "mtp")
        idx = self.ninfer_spec_combo.findData(spec)
        if idx >= 0:
            self.ninfer_spec_combo.setCurrentIndex(idx)
        draft = str(g("ninfer_draft_tokens", 3)).strip()
        self.ninfer_draft_auto_check.setChecked(draft.lower() == "auto")
        if draft.lower() != "auto":
            self.ninfer_draft_spin.setValue(int(draft or 3))
        self.ninfer_lmhead_check.setChecked(g("ninfer_lm_head_draft", True))
        self.ninfer_vision_check.blockSignals(True)
        self.ninfer_vision_check.setChecked(g("ninfer_vision", False))
        self.ninfer_vision_check.blockSignals(False)
        self.ninfer_model_id_input.setText(str(g("ninfer_model_id", "")))
        self.ninfer_binary_input.setText(str(g("ninfer_binary", "")))
        self.ninfer_rope_factor_input.setText(str(g("ninfer_rope_scaling_factor", 0.0)))
        self.ninfer_rope_orig_ctx_input.setText(str(g("ninfer_rope_original_context", 262144)))
        self.ninfer_host_kv_input.setText(str(g("ninfer_host_kv_mib", 0)))
        self.ninfer_default_max_tokens_input.setText(str(g("ninfer_default_max_tokens", 0)))
        self.ninfer_tolerant_check.setChecked(g("ninfer_tolerant_tool_calls", False))
        self.ninfer_preserve_thinking_check.setChecked(g("ninfer_preserve_thinking", False))
        self.ninfer_device_state_slots_input.setText(str(g("ninfer_device_state_slots", 0)))
        self.ninfer_host_state_slots_input.setText(str(g("ninfer_host_state_slots", 0)))
        self.ninfer_max_pending_input.setText(str(g("ninfer_max_pending_requests", 0)))
        self.ninfer_max_private_input.setText(str(g("ninfer_max_private_continuations", 0)))
        self.ninfer_max_shared_input.setText(str(g("ninfer_max_shared_prefixes", 0)))
        self.ninfer_pending_timeout_input.setText(str(g("ninfer_pending_timeout_ms", 0)))
        self.ninfer_thinking_budget_input.setText(str(g("ninfer_default_thinking_budget", 0)))
        self.ninfer_prefill_chunk_input.setText(str(g("ninfer_prefill_chunk", 0)))
        self.ninfer_media_cache_input.setText(str(int(g("ninfer_media_cache_mib", 0))))
        self.ninfer_media_live_input.setText(str(int(g("ninfer_media_live_mib", 0))))
        end_mode = str(g("ninfer_end_in_thinking", ""))
        idx = self.ninfer_end_thinking_combo.findData(end_mode)
        self.ninfer_end_thinking_combo.setCurrentIndex(idx if idx >= 0 else 0)
        prompt_mode = str(g("ninfer_claude_code_prompt", ""))
        idx = self.ninfer_claude_prompt_combo.findData(prompt_mode)
        self.ninfer_claude_prompt_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.ninfer_restore_reasoning_check.setChecked(
            g("ninfer_restore_tool_reasoning", False)
        )
        self.ninfer_cache_tool_hold_input.setText(str(g("ninfer_cache_tool_hold_secs", 0)))
        self.ninfer_cache_next_turn_input.setText(str(g("ninfer_cache_next_turn_ms", 0)))
        self.ninfer_host_context_input.setText(str(g("ninfer_host_context_mib", 0)))
        self.ninfer_prefix_cache_input.setText(str(g("ninfer_prefix_cache_file", "")))
        self.ninfer_prefix_save_input.setText(
            str(g("ninfer_prefix_cache_save_mins", 0))
        )
        # Halogen (conteneur) : chargé avec les moteurs alternatifs
        self._load_halogen_fields()

    def _load_halogen_fields(self):
        """Charge les réglages Halogen (conteneur halogen-flash-server)."""
        model_path = self.model_path_input.text().strip()
        g = lambda k, d: self.config.get_model_setting(model_path, k, d)
        self.halogen_image_input.setText(str(g("halogen_image", "")))
        self.halogen_vision_check.blockSignals(True)
        self.halogen_vision_check.setChecked(g("halogen_vision", False))
        self.halogen_vision_check.blockSignals(False)
        self.halogen_ctx_input.setText(str(int(g("halogen_ctx", 65536))))
        self.halogen_pool_input.setText(str(int(g("halogen_kv_pool", 65536))))
        self.halogen_max_tok_input.setText(str(int(g("halogen_max_tok", 32768))))
        self.halogen_slots_spin.setValue(max(1, int(g("halogen_kv_slots", 1) or 1)))
        self.halogen_pin_check.setChecked(g("halogen_pin_trunk", False))

    def _current_ninfer_variant(self) -> str:
        """Retourne la variante NInfer sélectionnée ('5090', '3090' ou 'nicefox')."""
        v = self.ninfer_variant_combo.currentData()
        return v if v in ("5090", "3090", "nicefox") else "5090"

    def _refresh_ninfer_group_title(self):
        labels = {"5090": "RTX 5090", "3090": "RTX 3090", "nicefox": "nicefox (co-l)"}
        v = self._current_ninfer_variant()
        self.ninfer_group.setTitle(f"🖥️ NInfer ({labels.get(v, v)})")

    def _rebuild_ninfer_kv_dtype_combo(self):
        """Reconstruit les options KV dtype selon la variante (rk8v4 = 3090 only)."""
        current = self.ninfer_kv_dtype_combo.currentText()
        self.ninfer_kv_dtype_combo.blockSignals(True)
        self.ninfer_kv_dtype_combo.clear()
        if self._current_ninfer_variant() == "3090":
            items = ["bf16", "int8", "rk8v4"]
        elif self._current_ninfer_variant() == "nicefox":
            items = ["nvfp4", "k8v4", "fp8", "bf16", "int8"]
        else:
            items = ["bf16", "int8", "fp8", "nvfp4"]
            # bf16p (12 bits + side record, 23 % de KV en moins) et les codecs
            # vq2/k4v2 (2-3 bits, pour viser 1M de contexte) : Infernix seul.
            if self.config.is_infernix_engine(self.model_path_input.text().strip()):
                items.extend(["bf16p", "k4v2", "vq2"])
        self.ninfer_kv_dtype_combo.addItems(items)
        idx = self.ninfer_kv_dtype_combo.findText(current)
        if idx >= 0:
            self.ninfer_kv_dtype_combo.setCurrentIndex(idx)
        self.ninfer_kv_dtype_combo.blockSignals(False)

    def _on_ninfer_variant_changed(self, _idx: int):
        """Met à jour le titre du groupe et les options KV dtype au changement de variante."""
        self._refresh_ninfer_group_title()
        self._rebuild_ninfer_kv_dtype_combo()

    def _on_ninfer_vision_toggled(self, checked: bool):
        """Ajuste le contexte selon l'activation de la vision (par variante).

        3090 (24 Go) : profil vision 32K (les poids ViT + scratch réduisent la
        VRAM dispo pour le KV).
        5090 (32 Go) : ne force plus le contexte — avec le fork gzenz
        (YaRN + NVFP4 KV), le contexte peut aller à 512k+ vision. La valeur
        reste celle choisie par l'utilisateur.
        """
        if self._current_ninfer_variant() == "3090":
            self.ninfer_ctx_input.setText("32768")
            self.ctx_input.setText("32768")

    def _load_config(self):
        """Charge la configuration : paramètres du modèle si dispo, sinon globaux."""
        iid = self.current_id
        model_path = self.config.instance_value(iid, "last_model", "")
        self.model_path_input.setText(model_path)
        g = lambda k, d: self.config.get_model_setting(model_path, k, d)

        self.mtp_path_input.setText(self.config.instance_value(iid, "last_mtp_model", ""))
        self.mmproj_path_input.setText(self.config.instance_value(iid, "last_mmproj_model", ""))
        self.draft_path_input.setText(self.config.instance_value(iid, "last_draft_model", ""))
        self.chat_template_input.setText(self.config.instance_value(iid, "chat_template", ""))
        self.display_name_input.setText(g("display_name", ""))
        self._set_backend_value(g("backend", self._effective_backend_default()))
        self._set_device_value(g("device", "auto"))
        self._set_default_device_value(self.config.get("default_device", ""))
        self.vision_max_side_spin.setValue(int(self.config.get("vision_image_max_side", 1024)))
        self.vision_quality_spin.setValue(int(self.config.get("vision_image_quality", 85)))
        self.ctx_input.setText(str(int(g("context_size", 32768))))
        self.batch_spin.setValue(int(g("batch_size", 2048)))
        self.ubatch_spin.setValue(int(g("ubatch_size", 1024)))
        self.gpu_layers_spin.setValue(int(g("gpu_layers", 999)))
        self.flash_attn_check.setChecked(g("flash_attn", True))
        self.no_kv_unified_check.setChecked(g("no_kv_unified", False))
        self.env_gfx_check.setChecked(g("env_hsa_override_gfx", True))
        self.env_umem_check.setChecked(g("env_unified_memory", True))
        self.env_ldlib_check.setChecked(g("env_prepend_ld_library_path", True))
        self.parallel_spin.setValue(int(g("parallel", 1)))
        self.cache_k_combo.setCurrentText(g("cache_type_k", "q8_0"))
        self.cache_v_combo.setCurrentText(g("cache_type_v", "q8_0"))
        self.mtp_check.setChecked(g("mtp_enabled", False))
        self.mtp_nmax_spin.setValue(int(g("mtp_n_max", 4)))
        self.mtp_pmin_spin.setValue(int(g("mtp_p_min", 0.55) * 100))
        self.mtp_psplit_spin.setValue(int(g("mtp_p_split", 0.10) * 100))
        self.mtp_ngram_check.setChecked(g("mtp_ngram", False))
        self.devices_input.setText(g("devices", ""))
        sm_idx = self.split_mode_combo.findData(g("split_mode", "layer"))
        if sm_idx >= 0:
            self.split_mode_combo.setCurrentIndex(sm_idx)
        self.tensor_split_input.setText(g("tensor_split", ""))
        self.main_gpu_spin.setValue(int(g("main_gpu", 0) or 0))
        self.mmproj_device_input.setText(g("mmproj_device", ""))

        # Charger les args spécifiques au modèle et mettre à jour le label
        self._load_model_args()
        self._update_model_label()
        self._load_ninfer_fields()
        self._apply_ninfer_mode()

    def _update_model_label(self):
        """Met à jour le label indiquant si le modèle a un profil sauvegardé."""
        model_path = self.model_path_input.text().strip()
        if model_path:
            model_name = self.config.display_model_name(model_path)
            if self.config.has_model_settings(model_path):
                self.adv_args_label.setText(
                    f"✅ Model profile active for {model_name} "
                    f"(all settings below are model-specific)"
                )
                self.adv_args_label.setStyleSheet("font-size: 11px; color: #34a853; font-weight: bold;")
            else:
                self.adv_args_label.setText(
                    f"🆕 No saved profile for {model_name} — using global defaults"
                )
                self.adv_args_label.setStyleSheet("font-size: 11px; color: #fbbc04;")
        else:
            self.adv_args_label.setText("")

    def _update_mmproj_placeholder(self):
        """Affiche dans le placeholder quel device vision sera utilisé en auto."""
        devs = [d.strip() for d in self.devices_input.text().split(",") if d.strip()]
        if len(devs) > 1:
            self.mmproj_device_input.setPlaceholderText(f"auto → {devs[-1]} (iGPU)")
        else:
            self.mmproj_device_input.setPlaceholderText("e.g. Vulkan0 (iGPU Strix)")

    def _show_gpu_memory(self):
        """Ouvre une fenêtre affichant la RAM disponible par device."""
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPlainTextEdit
        from PySide6.QtGui import QFont
        from src.utils import gpu_info

        dlg = QDialog(self)
        dlg.setWindowTitle("GPU / RAM memory")
        dlg.resize(600, 460)

        lay = QVBoxLayout(dlg)
        self._mem_text = QPlainTextEdit()
        self._mem_text.setReadOnly(True)
        self._mem_text.setFont(QFont("monospace", 9))
        lay.addWidget(self._mem_text)

        btn_row = QHBoxLayout()
        refresh_btn = QPushButton("🔄 Refresh")
        close_btn = QPushButton("Close")
        btn_row.addWidget(refresh_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        def fill():
            self._mem_text.setPlainText(gpu_info.format_text(gpu_info.collect()))

        refresh_btn.clicked.connect(fill)
        close_btn.clicked.connect(dlg.accept)
        fill()
        dlg.exec()

    def _set_backend_value(self, value: str):
        """Sélectionne un backend dans le combo (ajouté si absent).

        Le combo Backend se remplit via Detect avec tous les devices GPU
        (Vulkan0, Vulkan1, ROCm0, ...). Ici on garantit que la valeur
        sauvegardée (ex. Vulkan1) est présente et sélectionnée, même sans
        avoir cliqué sur Detect.
        """
        value = (value or "").strip() or "Vulkan0"
        self.backend_combo.blockSignals(True)
        idx = self.backend_combo.findData(value)
        if idx < 0:
            idx = self.backend_combo.findText(value)
        if idx < 0:
            self.backend_combo.addItem(value, value)
            idx = self.backend_combo.findData(value)
        self.backend_combo.setCurrentIndex(idx)
        self.backend_combo.blockSignals(False)

    def _set_device_value(self, value: str):
        """Sélectionne une valeur dans le sélecteur de GPU (ajoutée si absente)."""
        value = (value or "").strip()
        if not value or value.lower() == "auto":
            value = "auto"
        self.device_combo.blockSignals(True)
        if self.device_combo.findData(value) < 0:
            self.device_combo.addItem(value, value)
        idx = self.device_combo.findData(value)
        if idx >= 0:
            self.device_combo.setCurrentIndex(idx)
        self.device_combo.blockSignals(False)

    def _set_default_device_value(self, value: str):
        """Sélectionne le GPU par défaut des nouveaux modèles (ajouté si absent).

        "" = « — use Backend (legacy) — ».
        """
        value = (value or "").strip()
        self.default_device_combo.blockSignals(True)
        if self.default_device_combo.findData(value) < 0:
            self.default_device_combo.addItem(value or "custom", value)
        idx = self.default_device_combo.findData(value)
        if idx >= 0:
            self.default_device_combo.setCurrentIndex(idx)
        self.default_device_combo.blockSignals(False)

    def _effective_backend_default(self) -> str:
        """Backend affiché pour un modèle SANS profil : default_device s'il est
        défini (ex. Vulkan1 = Strix), sinon Vulkan0 (comportement legacy)."""
        return self.config.default_device() or "Vulkan0"

    def _detect_devices(self):
        """Liste les GPUs disponibles via llama-server --list-devices."""
        self.detect_devices_btn.setEnabled(False)
        self.detect_devices_btn.setText("Detecting...")
        QApplication.processEvents()
        devices = self.server.list_devices()
        self.detect_devices_btn.setEnabled(True)
        self.detect_devices_btn.setText("🔄 Detect")

        current = self.device_combo.currentData() or "auto"
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItem("Auto (default)", "auto")
        for name, desc in devices:
            label = f"{name} — {desc}" if desc else name
            self.device_combo.addItem(label, name)
        self.device_combo.blockSignals(False)
        self._set_device_value(current)

        # Remplit aussi le combo Backend avec les devices détectés, pour
        # pouvoir choisir Vulkan1/Vulkan2 (ex. eGPU NVIDIA en plus de l'iGPU).
        backend_current = self.backend_combo.currentData() or self.backend_combo.currentText() or "Vulkan0"
        self.backend_combo.blockSignals(True)
        self.backend_combo.clear()
        self.backend_combo.addItem("Vulkan0", "Vulkan0")
        self.backend_combo.addItem("ROCm0", "ROCm0")
        for name, desc in devices:
            label = f"{name} — {desc}" if desc else name
            idx = self.backend_combo.findData(name)
            if idx >= 0:
                self.backend_combo.setItemText(idx, label)
            else:
                self.backend_combo.addItem(label, name)
        self.backend_combo.blockSignals(False)
        self._set_backend_value(backend_current)

        # Remplit aussi le combo « Default GPU (new models) » (global).
        default_current = self.default_device_combo.currentData() or ""
        self.default_device_combo.blockSignals(True)
        self.default_device_combo.clear()
        self.default_device_combo.addItem("— use Backend (legacy) —", "")
        for name, desc in devices:
            label = f"{name} — {desc}" if desc else name
            self.default_device_combo.addItem(label, name)
        self.default_device_combo.blockSignals(False)
        self._set_default_device_value(default_current)

        if not devices:
            QMessageBox.information(
                self, "GPU / Device",
                "No device detected.\n"
                "Compile ROCmFPX first (ROCmFPX tab), then try again."
            )

    def _on_model_path_changed(self):
        """Appelé quand le chemin du modèle change : recharge TOUS les paramètres
        spécifiques au modèle (pas seulement les arguments avancés)."""
        self._load_model_args()
        self._update_model_label()
        self._reload_model_specific_fields()

    def _reload_model_specific_fields(self):
        """Recharge tous les champs de l'UI depuis les paramètres du modèle
        courant, sans toucher au champ model_path (évite la récursion)."""
        model_path = self.model_path_input.text().strip()
        g = lambda k, d: self.config.get_model_setting(model_path, k, d)

        self._set_backend_value(g("backend", self._effective_backend_default()))
        self._set_device_value(g("device", "auto"))
        self._set_default_device_value(self.config.get("default_device", ""))
        raw_ctx = str(int(g("context_size", 32768)))
        self.ctx_input.setText(raw_ctx)
        # Forcer la mise à jour du slider
        try:
            val = int(raw_ctx)
            closest = min(range(len(self._ctx_steps)),
                          key=lambda i: abs(self._ctx_steps[i] - val))
            self.ctx_slider.blockSignals(True)
            self.ctx_slider.setValue(closest)
            self.ctx_slider.blockSignals(False)
        except ValueError:
            pass
        self.batch_spin.setValue(int(g("batch_size", 2048)))
        self.ubatch_spin.setValue(int(g("ubatch_size", 1024)))
        self.gpu_layers_spin.setValue(int(g("gpu_layers", 999)))
        self.flash_attn_check.setChecked(g("flash_attn", True))
        self.no_kv_unified_check.setChecked(g("no_kv_unified", False))
        self.env_gfx_check.setChecked(g("env_hsa_override_gfx", True))
        self.env_umem_check.setChecked(g("env_unified_memory", True))
        self.env_ldlib_check.setChecked(g("env_prepend_ld_library_path", True))
        self.parallel_spin.setValue(int(g("parallel", 1)))
        self.cache_k_combo.setCurrentText(g("cache_type_k", "q8_0"))
        self.cache_v_combo.setCurrentText(g("cache_type_v", "q8_0"))
        self.mtp_check.setChecked(g("mtp_enabled", False))
        self.mtp_nmax_spin.setValue(int(g("mtp_n_max", 4)))
        self.mtp_pmin_spin.setValue(int(g("mtp_p_min", 0.55) * 100))
        self.mtp_psplit_spin.setValue(int(g("mtp_p_split", 0.10) * 100))
        self.mtp_ngram_check.setChecked(g("mtp_ngram", False))
        self.devices_input.setText(g("devices", ""))
        sm_idx = self.split_mode_combo.findData(g("split_mode", "layer"))
        if sm_idx >= 0:
            self.split_mode_combo.setCurrentIndex(sm_idx)
        self.tensor_split_input.setText(g("tensor_split", ""))
        self.main_gpu_spin.setValue(int(g("main_gpu", 0) or 0))
        self.mmproj_device_input.setText(g("mmproj_device", ""))
        self.display_name_input.setText(g("display_name", ""))
        self._load_ninfer_fields()
        self._apply_ninfer_mode()

    def _load_model_args(self):
        """Load model-specific advanced arguments."""
        model_path = self.model_path_input.text().strip()
        if model_path:
            args = self.config.get_model_args(model_path)
            self.adv_args_input.setText(args)
        else:
            self.adv_args_input.setText(self.config.get("advanced_args", ""))

    def _save_config(self):
        iid = self.current_id
        model_path = self.model_path_input.text().strip()
        self.config.set_instance_value(iid, "last_model", model_path)
        self.config.set_instance_value(iid, "last_mtp_model", self.mtp_path_input.text())
        self.config.set_instance_value(iid, "last_mmproj_model", self.mmproj_path_input.text())
        self.config.set_instance_value(iid, "last_draft_model", self.draft_path_input.text())
        self.config.set_instance_value(iid, "chat_template", self.chat_template_input.text())

        # Construire le dict des paramètres à sauvegarder
        if self._current_is_ninfer():
            raw_ctx = self.ninfer_ctx_input.text().strip()
        else:
            raw_ctx = self.ctx_input.text().strip()
        try:
            ctx_val = int(raw_ctx)
        except ValueError:
            ctx_val = 32768

        settings = {
            "backend": self.backend_combo.currentData() or self.backend_combo.currentText(),
            "device": self.device_combo.currentData() or "auto",
            "context_size": ctx_val,
            "batch_size": self.batch_spin.value(),
            "ubatch_size": self.ubatch_spin.value(),
            "gpu_layers": self.gpu_layers_spin.value(),
            "flash_attn": self.flash_attn_check.isChecked(),
            "no_kv_unified": self.no_kv_unified_check.isChecked(),
            "env_hsa_override_gfx": self.env_gfx_check.isChecked(),
            "env_unified_memory": self.env_umem_check.isChecked(),
            "env_prepend_ld_library_path": self.env_ldlib_check.isChecked(),
            "parallel": self.parallel_spin.value(),
            "cache_type_k": self.cache_k_combo.currentText(),
            "cache_type_v": self.cache_v_combo.currentText(),
            "mtp_enabled": self.mtp_check.isChecked(),
            "mtp_n_max": self.mtp_nmax_spin.value(),
            "mtp_p_min": self.mtp_pmin_spin.value() / 100.0,
            "mtp_p_split": self.mtp_psplit_spin.value() / 100.0,
            "mtp_ngram": self.mtp_ngram_check.isChecked(),
            "devices": self.devices_input.text().strip(),
            "split_mode": self.split_mode_combo.currentData(),
            "tensor_split": self.tensor_split_input.text().strip(),
            "main_gpu": self.main_gpu_spin.value(),
            "mmproj_device": self.mmproj_device_input.text().strip(),
            "ninfer_kv_capacity": self.ninfer_kv_capacity_input.text().strip(),
            "ninfer_kv_dtype": self.ninfer_kv_dtype_combo.currentText(),
            "ninfer_max_concurrency": self.ninfer_concurrency_spin.value(),
            "ninfer_spec": self.ninfer_spec_combo.currentData(),
            "ninfer_draft_tokens": (
                "auto" if self.ninfer_draft_auto_check.isChecked()
                else self.ninfer_draft_spin.value()
            ),
            "ninfer_lm_head_draft": self.ninfer_lmhead_check.isChecked(),
            "ninfer_vision": self.ninfer_vision_check.isChecked(),
            "ninfer_model_id": self.ninfer_model_id_input.text().strip(),
            "ninfer_variant": self.ninfer_variant_combo.currentData(),
            "ninfer_binary": self.ninfer_binary_input.text().strip(),
            "ninfer_rope_scaling_factor": self.ninfer_rope_factor_input.text().strip(),
            "ninfer_rope_original_context": self.ninfer_rope_orig_ctx_input.text().strip(),
            "ninfer_host_kv_mib": self.ninfer_host_kv_input.text().strip(),
            "ninfer_default_max_tokens": self.ninfer_default_max_tokens_input.text().strip(),
            "ninfer_tolerant_tool_calls": self.ninfer_tolerant_check.isChecked(),
            "ninfer_preserve_thinking": self.ninfer_preserve_thinking_check.isChecked(),
            "ninfer_device_state_slots": self.ninfer_device_state_slots_input.text().strip(),
            "ninfer_host_state_slots": self.ninfer_host_state_slots_input.text().strip(),
            "ninfer_max_pending_requests": self.ninfer_max_pending_input.text().strip(),
            "ninfer_max_private_continuations": self.ninfer_max_private_input.text().strip(),
            "ninfer_max_shared_prefixes": self.ninfer_max_shared_input.text().strip(),
            "ninfer_pending_timeout_ms": self.ninfer_pending_timeout_input.text().strip(),
            "ninfer_default_thinking_budget": self.ninfer_thinking_budget_input.text().strip(),
            "ninfer_prefill_chunk": self.ninfer_prefill_chunk_input.text().strip(),
            "ninfer_media_cache_mib": self._parse_int(self.ninfer_media_cache_input.text(), 0),
            "ninfer_media_live_mib": self._parse_int(self.ninfer_media_live_input.text(), 0),
            "ninfer_end_in_thinking": self.ninfer_end_thinking_combo.currentData() or "",
            "ninfer_claude_code_prompt": self.ninfer_claude_prompt_combo.currentData() or "",
            "ninfer_restore_tool_reasoning": self.ninfer_restore_reasoning_check.isChecked(),
            "ninfer_cache_tool_hold_secs": self._parse_int(self.ninfer_cache_tool_hold_input.text(), 0),
            "ninfer_cache_next_turn_ms": self._parse_int(self.ninfer_cache_next_turn_input.text(), 0),
            "ninfer_host_context_mib": self._parse_int(self.ninfer_host_context_input.text(), 0),
            "ninfer_prefix_cache_file": self.ninfer_prefix_cache_input.text().strip(),
            "ninfer_prefix_cache_save_mins": self._parse_int(self.ninfer_prefix_save_input.text(), 0),
            "halogen_image": self.halogen_image_input.text().strip(),
            "halogen_vision": self.halogen_vision_check.isChecked(),
            "halogen_ctx": self._parse_int(self.halogen_ctx_input.text(), 65536),
            "halogen_kv_pool": self._parse_int(self.halogen_pool_input.text(), 65536),
            "halogen_max_tok": self._parse_int(self.halogen_max_tok_input.text(), 32768),
            "halogen_kv_slots": self.halogen_slots_spin.value(),
            "halogen_pin_trunk": self.halogen_pin_check.isChecked(),
        }

        if model_path:
            # Sauvegarder dans le profil du modèle
            settings["display_name"] = self.display_name_input.text().strip()
            self.config.set_model_settings(model_path, settings)
            # Sauvegarder aussi les args avancés
            self.config.set_model_args(model_path, self.adv_args_input.text())
        else:
            # Pas de modèle sélectionné → sauvegarde globale (fallback)
            for k, v in settings.items():
                self.config.set(k, v)
            self.config.set("advanced_args", self.adv_args_input.text())

        # GPU par défaut des nouveaux modèles (réglage GLOBAL, pas par modèle)
        self.config.set("default_device", self.default_device_combo.currentData() or "")
        # Compression des images vision (réglages GLOBALS)
        self.config.set("vision_image_max_side", self.vision_max_side_spin.value())
        self.config.set("vision_image_quality", self.vision_quality_spin.value())
        self.config.save()

        # Mettre à jour le label
        self._update_model_label()

        model_name = self.config.display_model_name(model_path) if model_path else "Global"
        QMessageBox.information(
            self, "Configuration",
            f"Configuration de l'instance {iid} sauvegardée pour {model_name} ✓"
        )

    def _reset_config(self):
        iid = self.current_id
        # Réinitialiser les chemins spécifiques à l'instance
        for key in ("last_model", "last_mtp_model", "last_mmproj_model",
                    "last_draft_model", "chat_template"):
            self.config.set_instance_value(iid, key, "")
        # Supprimer le profil du modèle courant (retour aux défauts globaux)
        model_path = self.model_path_input.text().strip()
        if model_path:
            self.config.remove_model_settings(model_path)
        self.config.save()
        self._load_config()
        QMessageBox.information(self, "Configuration",
                                f"Configuration de l'instance {iid} réinitialisée ✓")

    def _copy_params(self):
        """Copie les paramètres batch/ubatch/cache/MTP/flash attn/advanced args."""
        parts = []

        # Batch & Ubatch
        b = self.batch_spin.value()
        u = self.ubatch_spin.value()
        parts.append(f"--batch-size {b}")
        parts.append(f"--ubatch-size {u}")

        # Cache K/V
        ck = self.cache_k_combo.currentText()
        cv = self.cache_v_combo.currentText()
        parts.append(f"--cache-type-k {ck}")
        parts.append(f"--cache-type-v {cv}")

        # MTP n-max
        nm = self.mtp_nmax_spin.value()
        parts.append(f"--spec-draft-n-max {nm}")

        # Flash Attention (seulement si coché)
        if self.flash_attn_check.isChecked():
            parts.append("--flash-attn on")

        # MTP p-min / p-split
        pmin = self.mtp_pmin_spin.value()
        psplit = self.mtp_psplit_spin.value()
        parts.append(f"--spec-draft-p-min {pmin / 100:.2f}")
        parts.append(f"--spec-draft-p-split {psplit / 100:.2f}")

        # GPU / Device
        dev = self.device_combo.currentData() or "auto"
        if dev.lower() != "auto":
            parts.append(f"-dev {dev}")

        # Advanced args
        adv = self.adv_args_input.text().strip()
        if adv:
            parts.append(adv)

        cmd = " ".join(parts)
        QApplication.clipboard().setText(cmd)

    def _browse_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select a model",
            str(self.config.models_path),
            "Model Files (*.gguf *.ninfer *.infernix *.hgn);;GGUF Files (*.gguf);;"
            "NInfer Files (*.ninfer *.infernix);;Halogen Checkpoints (*.hgn);;All Files (*)"
        )
        if path:
            self.model_path_input.setText(path)

    def _browse_mtp(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select MTP companion",
            str(self.config.models_path),
            "GGUF Files (*.gguf);;All Files (*)"
        )
        if path:
            self.mtp_path_input.setText(path)

    def _browse_mmproj(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Vision model (mmproj)",
            str(self.config.models_path),
            "GGUF Files (*.gguf);;All Files (*)"
        )
        if path:
            self.mmproj_path_input.setText(path)

    def _browse_draft(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Draft model",
            str(self.config.models_path),
            "GGUF Files (*.gguf);;All Files (*)"
        )
        if path:
            self.draft_path_input.setText(path)

    def _browse_template(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Chat Template",
            str(Path.home()),
            "Jinja Templates (*.jinja *.j2);;All Files (*)"
        )
        if path:
            self.chat_template_input.setText(path)
