import re, pathlib, math
from typing import TypeAlias, List, Optional, Protocol
from pyswx.api.sldworks.interfaces import IComponent2, IBodyFolder, IBody2, IFace2, IFeature
from pyswx.api.swconst.enumerations import SWBodyFolderFeatureTypE, SWBodyTypeE, SWDocumentTypesE, SWSaveAsOptionsE, SWSaveAsVersionE

from .i_model_doc_utils import ValidModelName, validate_and_parse_model_name
from . import i_feature_utils, i_body_utils

import utils

__all__ = [
    'ValidComponentName',
    'validate_and_parse_component_name',
    'get_solid_body_folders_in_component',
    'detect_folder_for_body_in_component',
    'save_body_from_component_like_step',
    'IFaceDetectionProtocol',
    'FaceWithLargestSurfaceOnSheetBodyDetecter',
    'save_body_from_component_like_dxf',
]


class ValidComponentName:
    AssemblyNumbers: TypeAlias = List[int]

    def __init__(self, valid_model_name: ValidModelName, configuration_name: str, assembly_number: AssemblyNumbers):
        self.__valid_model_name = valid_model_name
        self.__configuration_name = configuration_name
        self.__assembly_number = assembly_number

    def __str__(self) -> str:
        return f"{self.valid_model_name} {self.assembly_number}"

    @property
    def valid_model_name(self) -> ValidModelName:
        return self.__valid_model_name

    @property
    def configuration_name(self) -> str:
        return self.__configuration_name

    @property
    def assembly_number(self) -> AssemblyNumbers:
        return self.__assembly_number


def validate_and_parse_component_name(component: IComponent2) -> ValidComponentName:
    """
    Validate and parse name of the SW-IComponent2.
    """
    try:
        component_name = component.name2
        valid_model_name = validate_and_parse_model_name(component.get_model_doc2())
        try:
            assembly_number_extraction = component_name.replace(valid_model_name.model_name, '')
            if valid_model_name.assembly_name:
                assembly_number_extraction = assembly_number_extraction.replace(valid_model_name.assembly_name, '')
            assembly_number_extraction = assembly_number_extraction.replace('-', '', -1)
            assembly_number_extraction = assembly_number_extraction.replace('^', '', -1)
            assembly_numbers = [int(string_number) for string_number in re.findall(r'\d+', assembly_number_extraction)]
        except:
            raise Exception(f"impossible extract assembly number from component '{component_name}'")
        return ValidComponentName(valid_model_name, component.referenced_configuration, assembly_numbers)
    except Exception as error:
        raise Exception(f"component name '{component_name}' has unsatisfied condition -> {error}")


def get_solid_body_folders_in_component(component: IComponent2, use_cache: bool = True) -> List[IBodyFolder]:
    """
    Get all folders with solid bodies in the component.
    """

    def get_first_feature(component: IComponent2) -> IFeature:
        """Head of the FeatureManager tree that actually contains SolidBodyFolder nodes"""
        referenced_configuration = component.referenced_configuration
        referenced_model = component.get_model_doc2()
        configuration_manager = referenced_model.configuration_manager
        active_configuration_name = configuration_manager.active_configuration.name
        if referenced_configuration and active_configuration_name != referenced_configuration:
            assert referenced_model.show_configuration2(referenced_configuration)
            utils.logger.warning.log_line(f"change active configuration of model from '{active_configuration_name}' to '{referenced_configuration}'")
        if referenced_model is not None and referenced_model.get_type() == SWDocumentTypesE.SW_DOC_PART and component.get_parent() is None:
            return referenced_model.first_feature
        return component.first_feature

    if not hasattr(get_solid_body_folders_in_component, 'component_folders_cache'):
        setattr(get_solid_body_folders_in_component, 'component_folders_cache', {})
    component_folders_cache = getattr(get_solid_body_folders_in_component, 'component_folders_cache')
    # ---
    cache_key = f"{component.get_model_doc2().get_path_name().stem} ({component.referenced_configuration})"
    cached_folders = component_folders_cache.get(cache_key, None)
    if not cached_folders or use_cache == False:
        cached_folders = i_feature_utils.select_solid_body_folders_in_feature_list(get_first_feature(component))
        component_folders_cache[cache_key] = cached_folders
    return cached_folders


def detect_folder_for_body_in_component(component: IComponent2, body: IBody2, use_cache: bool = True) -> Optional[IBodyFolder]:
    """
    Detect the containing body folder for a given body in the component.
    """
    folders = get_solid_body_folders_in_component(component, use_cache)
    for folder in folders:
        for body_in_folder in folder.get_bodies():
            if body_in_folder.name == body.name:
                folder_type = folder.type
                if folder_type == SWBodyFolderFeatureTypE.SW_SOLID_BODY_FOLDER:
                    return None
                elif folder_type == SWBodyFolderFeatureTypE.SW_BODY_SUB_FOLDER:
                    return folder
                else:
                    raise Exception(f"body '{body.name}' is found in unexpected folder: folder's type is {folder_type}, name is '{folder.name}'")
    # exception
    folders_info = []
    for folder in folders:
        bodies_names = [b.name for b in folder.get_bodies()]
        folders_info.append(f"  - {folder.get_feature().name}: {bodies_names}")

    details = "\n".join(folders_info) if folders_info else "  (no folders found)"

    raise ValueError(f"Cannot detect folder for the body '{body.name}' "
                     f"in the component '{component.name2} ({component.referenced_configuration})'.\n"
                     f"Component's folders and their bodies:\n"
                     f"{details}")


def detect_root_body_in_component(component: IComponent2, body: IBody2) -> IBody2:
    """Return an equivalent *root* body from the owning root component"""

    try:
        root_model = component.get_model_doc2()
        active_configuration = root_model.configuration_manager.active_configuration
        active_configuration_name = active_configuration.name
        target_configuration_name = component.referenced_configuration
        if target_configuration_name and target_configuration_name != active_configuration_name:
            if root_model.show_configuration2(target_configuration_name) is False:
                raise Exception(f"cannot show and activate '{target_configuration_name}'-configuration in '{root_model.get_path_name().name}'-model")
            active_configuration = root_model.configuration_manager.active_configuration

        root_component = active_configuration.get_root_component3(False)
        root_bodies = root_component.get_bodies2(SWBodyTypeE.SW_SOLID_BODY)
        for root_body in root_bodies:
            if i_body_utils.is_two_body_equal(root_body, body):
                return root_body
        raise Exception(f"no body with name '{body.name}' among available bodies: {[body.name for body in root_bodies]}")
    except Exception as error:
        raise Exception(f"cannot detect root-body in component-'{component.name2}' by reference-body-'{body.name}': {error}")


def save_body_from_component_like_step(component: IComponent2, body: IBody2, step_save_path: pathlib.Path):
    """
    Export a specific body from component as STEP file by matching equivalent root body.
    """
    try:
        step_save_path.parent.mkdir(parents=True, exist_ok=True)

        root_model = component.get_model_doc2()
        root_body = detect_root_body_in_component(component, body)
        root_model.clear_selection2(True)
        root_body.select_2(False)
        root_model.extension.save_as_3(name=step_save_path,
                                       version=SWSaveAsVersionE.SW_SAVE_AS_CURRENT_VERSION,
                                       options=SWSaveAsOptionsE.SW_SAVE_AS_OPTIONS_SILENT,
                                       export_data=None,
                                       advanced_save_as_options=None)
    except Exception as error:
        raise Exception(f"cannot save '{body.name}'-body in STEP file '{step_save_path}': {error}")


class IFaceDetectionProtocol(Protocol):
    """Callable interface for selecting a face from a set of body faces"""

    def __call__(self, body_faces: List[IFace2]) -> IFace2:
        ...


class FaceWithLargestSurfaceOnSheetBodyDetecter(IFaceDetectionProtocol):
    """Selects a face suitable for DXF export from a sheet-like body"""

    def __call__(self, body_faces: List[IFace2]) -> IFace2:
        surfaces_info = []
        for face in body_faces:
            surface = face.get_surface()
            surfaces_info.append([face.get_area(), surface.is_plane(), face])
        surfaces_info = sorted(surfaces_info, key=lambda x: x[0], reverse=True)
        s_1st = surfaces_info[0]
        s_2nd = surfaces_info[1]
        s_3rd = surfaces_info[2]
        if not (s_1st[1] is True and s_2nd[1] is True):
            raise Exception(f'first two surfaces should be planar')
        if not (math.isclose(s_1st[0], s_2nd[0], abs_tol=1e-10) and s_2nd[0] > s_3rd[0]):
            raise Exception(f'first two surfaces should be equal and be greater then other')
        return s_1st[2]


import time
import pathlib
from typing import Optional


def save_body_from_component_like_dxf(component: IComponent2,
                                      body: IBody2,
                                      dxf_save_path: pathlib.Path,
                                      target_face_detector: Optional[IFaceDetectionProtocol] = None,
                                      max_attempts: int = 5,
                                      retry_delay: float = 0.2) -> None:
    """Export a single body from a component as DXF with retry logic."""
    if target_face_detector is None:
        target_face_detector = FaceWithLargestSurfaceOnSheetBodyDetecter()

    try:
        dxf_save_path.parent.mkdir(parents=True, exist_ok=True)

        root_model = component.get_model_doc2()
        root_body = detect_root_body_in_component(component, body)
        root_model.clear_selection2(True)
        target_face = target_face_detector(root_body.get_faces())

        last_error: Optional[Exception] = None
        for attempt in range(1, max_attempts + 1):
            try:
                root_model.clear_selection2(True)
                select_data = root_model.selection_manager.create_select_data()

                if not target_face.select_4(False, select_data):
                    raise RuntimeError("Cannot select target face")

                # Приводим Path к str, так как SolidWorks API ожидает строку, а не объект Path
                if not root_model.export_to_DXF(dxf_save_path):
                    raise RuntimeError("SolidWorks export_to_DXF returned False")

                # Проверяем, что файл физически появился на диске
                if not dxf_save_path.exists():
                    raise RuntimeError("DXF file was not created on disk")

                return  # Успешный экспорт — выходим из функции

            except Exception as attempt_error:
                last_error = attempt_error
                if attempt < max_attempts:
                    time.sleep(retry_delay)

        raise RuntimeError(f"Failed after {max_attempts} attempts. Last error: {last_error}")

    except Exception as error:
        raise Exception(f"Cannot save '{body.name}' body to DXF file '{dxf_save_path}':\n"
                        f"  Reason: {error}") from error
