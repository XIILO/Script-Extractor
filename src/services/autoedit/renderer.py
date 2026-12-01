# -*- coding: utf-8 -*-
import os
import copy
from abc import ABC
from typing import Dict, Any, Type
from jinja2 import Environment, FileSystemLoader
from src.core.logger import logger
from src.services.autoedit.config import TEMPLATES_DIR, format_file_uri
from src.services.autoedit.timeline_engine import convert_state_to_xml_context

class BaseTimelineExporter(ABC):
    """
    Lớp cơ sở trừu tượng cho mọi bộ xuất bản Timeline (NLE Exporter).
    Áp dụng Template Method Pattern: Quản lý logic nạp template và ghi file thống nhất.
    """
    name: str = "base"
    display_name: str = "Base Exporter"
    file_extension: str = ".xml"
    default_filename: str = "timeline.xml"
    template_name: str = "timeline_premiere.xml"
    uri_schema: str = "premiere"

    def prepare_context(self, timeline_state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Biến đổi Domain Timeline State thành Context phù hợp với NLE mục tiêu.
        Tự động chuẩn hóa toàn bộ file.path và clip.path sang URI chuẩn của phần mềm.
        """
        state_copy = copy.deepcopy(timeline_state)
        for track in state_copy.get("tracks", []):
            for clip in track.get("clips", []):
                # =========================================================================
                # [CỐT LÕI HỌC TỪ AUTOEDIT_AI] KHỬ LỖI %3A TRONG ĐƯỜNG DẪN PREMIERE PRO XML
                # Lý do: Premiere Pro trên Windows không nhận diện được ổ đĩa nếu dấu ':' bị
                # mã hóa thành '%3a'. Chuẩn hóa về dạng file://localhost/C:/... sạch 100%.
                # =========================================================================
                file_obj = clip.get("file")
                if file_obj and "path" in file_obj:
                    raw_uri = format_file_uri(file_obj["path"], schema=self.uri_schema)
                    file_obj["path"] = raw_uri.replace("%3a", ":").replace("%3A", ":")
                if "path" in clip:
                    raw_uri = format_file_uri(clip["path"], schema=self.uri_schema)
                    clip["path"] = raw_uri.replace("%3a", ":").replace("%3A", ":")

                # Chuẩn hóa URI cho các clip con bên trong Nested Sequence nếu có
                if clip.get("is_nested") and "nested_sequence" in clip:
                    for sub_clip in clip["nested_sequence"].get("clips", []):
                        sub_file = sub_clip.get("file")
                        if sub_file and "path" in sub_file:
                            raw_sub_uri = format_file_uri(sub_file["path"], schema=self.uri_schema)
                            sub_file["path"] = raw_sub_uri.replace("%3a", ":").replace("%3A", ":")
                        if "path" in sub_clip:
                            raw_sub_uri = format_file_uri(sub_clip["path"], schema=self.uri_schema)
                            sub_clip["path"] = raw_sub_uri.replace("%3a", ":").replace("%3A", ":")

        return convert_state_to_xml_context(state_copy)

    def export(self, timeline_state: Dict[str, Any], output_dir: str, filename: str = None) -> str:
        """Thực thi render XML/FCPXML và ghi ra đĩa cứng."""
        target_filename = filename or self.default_filename
        if not target_filename.lower().endswith(self.file_extension):
            target_filename += self.file_extension

        render_context = self.prepare_context(timeline_state)
        env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=True)
        template = env.get_template(self.template_name)
        rendered_text = template.render(**render_context).lstrip()

        os.makedirs(output_dir, exist_ok=True)
        output_path = os.path.join(output_dir, target_filename)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(rendered_text)
        logger.info(f"[{self.display_name}] Xuất Timeline thành công: {output_path}")
        return output_path

class ExporterRegistry:
    """Registry quản lý danh sách các NLE Exporter có thể cắm ghép (Pluggable Architecture)."""
    _registry: Dict[str, Type[BaseTimelineExporter]] = {}

    @classmethod
    def register(cls, exporter_cls: Type[BaseTimelineExporter]) -> Type[BaseTimelineExporter]:
        cls._registry[exporter_cls.name] = exporter_cls
        return exporter_cls

    @classmethod
    def get(cls, name: str) -> BaseTimelineExporter:
        exporter_cls = cls._registry.get(name)
        if not exporter_cls:
            available = ", ".join(cls._registry.keys())
            raise ValueError(f"Không tìm thấy Exporter cho '{name}'. Danh sách hỗ trợ: [{available}]")
        return exporter_cls()

    @classmethod
    def list_exporters(cls) -> Dict[str, str]:
        return {k: v.display_name for k, v in cls._registry.items()}

@ExporterRegistry.register
class PremiereXMLExporter(BaseTimelineExporter):
    name = "premiere"
    display_name = "Adobe Premiere Pro (*.xml)"
    file_extension = ".xml"
    default_filename = "final_timeline_premiere.xml"
    template_name = "timeline_premiere.xml"
    uri_schema = "premiere"

@ExporterRegistry.register
class DaVinciResolveXMLExporter(BaseTimelineExporter):
    name = "davinci"
    display_name = "DaVinci Resolve XML (*.xml)"
    file_extension = ".xml"
    default_filename = "final_timeline_davinci.xml"
    template_name = "timeline_premiere.xml"
    uri_schema = "davinci"

@ExporterRegistry.register
class FinalCutProXMLExporter(BaseTimelineExporter):
    name = "fcpxml_legacy"
    display_name = "Final Cut Pro 7 / Generic XML (*.xml)"
    file_extension = ".xml"
    default_filename = "final_timeline_fcp7.xml"
    template_name = "timeline_premiere.xml"
    uri_schema = "standard"
