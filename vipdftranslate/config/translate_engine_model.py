import logging
import re
import shlex
import typing
from dataclasses import dataclass
from inspect import getdoc
from types import NoneType
from typing import Literal
from typing import TypeAlias

from pydantic import BaseModel
from pydantic import Field
from pydantic import create_model

# any field in SENSITIVE_FIELDS will be masked in GUI
GUI_SENSITIVE_FIELDS = []
# any field in GUI_PASSWORD_FIELDS will be masked in GUI and treated as password
GUI_PASSWORD_FIELDS = []

logger = logging.getLogger(__name__)


def _clean_string(value: str | None) -> str | None:
    """Clean string by trimming whitespace"""
    if value is None:
        return None
    return value.strip()


def _clean_url(value: str | None) -> str | None:
    """Clean URL for OpenAI-compatible services"""
    if value is None:
        return None
    cleaned = value.strip().rstrip("/")
    # Remove /chat/completions suffix for OpenAI-compatible APIs
    cleaned = re.sub(r"/chat/completions/?$", "", cleaned)
    return cleaned.rstrip("/")


def _check_if_positive_float(value: str | None, field: str = "Value") -> str | None:
    """Check if a string can be parsed as a positive float"""
    if value is None:
        return None

    try:
        f = float(value)
    except ValueError as e:
        raise ValueError(f"{field} must be a float") from e

    if f <= 0:
        raise ValueError(f"{field} must be greater than 0")

    return value


class TranslateEngineSettingError(Exception):
    """Translate engine setting error"""

    def __init__(self, message: str):
        self.message = message
        super().__init__(self.message)


## Please add the translator configuration class below this location.

# Please note that all translator configurations must be of string type,
# otherwise the GUI will not function properly!
#
# You should implement validation of the translator configuration in validate_settings.
# And complete type conversion (if any) in the corresponding implementation of the translator.


class OpenAISettings(BaseModel):
    """OpenAI API settings"""

    translate_engine_type: Literal["OpenAI"] = Field(default="OpenAI")
    support_llm: Literal["yes", "no"] = Field(
        default="yes", description="Whether the translator supports LLM"
    )

    openai_model: str = Field(default="gpt-4o-mini", description="OpenAI model to use")
    openai_base_url: str | None = Field(
        default=None, description="Base URL for OpenAI API"
    )
    openai_api_key: str | None = Field(
        default=None, description="API key for OpenAI service"
    )
    openai_timeout: str | None = Field(
        default=None, description="Timeout (seconds) for OpenAI service"
    )
    openai_temperature: str | None = Field(
        default=None, description="Temperature for OpenAI service"
    )
    openai_reasoning_effort: str | None = Field(
        default=None,
        description="Reasoning effort for OpenAI service (minimal/low/medium/high)",
    )
    openai_enable_json_mode: bool | None = Field(
        default=None, description="Enable JSON mode for OpenAI service"
    )

    # This parameter contains a spelling error, but it will not be corrected for compatibility reasons.
    # For details, see: https://github.com/PDFMathTranslate-next/PDFMathTranslate-next/issues/175#issuecomment-3213568681
    openai_send_temprature: bool | None = Field(
        default=None, description="Send temprature to OpenAI service"
    )
    openai_send_reasoning_effort: bool | None = Field(
        default=None, description="Send reasoning effort to OpenAI service"
    )

    def validate_settings(self) -> None:
        if not self.openai_api_key:
            raise ValueError("OpenAI API key is required")
        self.openai_api_key = _clean_string(self.openai_api_key)
        self.openai_base_url = _clean_url(self.openai_base_url)
        self.openai_model = _clean_string(self.openai_model)
        self.openai_timeout = _check_if_positive_float(
            _clean_string(self.openai_timeout),
            field="Timeout",
        )
        self.openai_temperature = _clean_string(self.openai_temperature)
        self.openai_reasoning_effort = _clean_string(self.openai_reasoning_effort)
        if self.openai_send_temprature:
            if not self.openai_temperature:
                raise ValueError(
                    "Temperature is required when send temperature is enabled"
                )
            try:
                float(self.openai_temperature)
            except ValueError as e:
                raise ValueError("Temperature must be a float") from e
        if self.openai_send_reasoning_effort and not self.openai_reasoning_effort:
            raise ValueError(
                "Reasoning effort is required when send reasoning effort is enabled"
            )


GUI_PASSWORD_FIELDS.append("openai_api_key")
GUI_SENSITIVE_FIELDS.append("openai_base_url")


class BingSettings(BaseModel):
    """Bing Translation settings"""

    translate_engine_type: Literal["Bing"] = Field(default="Bing")

    def validate_settings(self) -> None:
        pass


class GoogleSettings(BaseModel):
    """Google Translation settings"""

    translate_engine_type: Literal["Google"] = Field(default="Google")

    def validate_settings(self) -> None:
        pass


class GeminiSettings(BaseModel):
    """Google Gemini API settings.

    Gemini is deliberately a separate engine from :class:`GoogleSettings`:
    Google Translate web does not require credentials or a model, while the
    Gemini REST API requires both an API key and an explicitly selected model.
    """

    translate_engine_type: Literal["Gemini"] = Field(default="Gemini")
    support_llm: Literal["yes", "no"] = Field(
        default="yes", description="Whether the translator supports LLM"
    )
    gemini_model: str = Field(
        default="",
        description="Gemini model selected by the user or configuration",
    )
    gemini_api_key: str | None = Field(
        default=None, description="API key for Google Gemini"
    )
    gemini_timeout: str | None = Field(
        default=None, description="Timeout (seconds) for Google Gemini"
    )

    def validate_settings(self) -> None:
        self.gemini_api_key = _clean_string(self.gemini_api_key)
        self.gemini_model = _clean_string(self.gemini_model) or ""
        if not self.gemini_api_key:
            raise ValueError("Gemini API key is required")
        if not self.gemini_model:
            raise ValueError("Gemini model is required")
        self.gemini_timeout = _check_if_positive_float(
            _clean_string(self.gemini_timeout), field="Gemini timeout"
        )


GUI_PASSWORD_FIELDS.append("gemini_api_key")


class DeepLSettings(BaseModel):
    """Bing Translation settings"""

    translate_engine_type: Literal["DeepL"] = Field(default="DeepL")
    deepl_auth_key: str | None = Field(default=None, description="DeepL auth key")

    def validate_settings(self) -> None:
        if not self.deepl_auth_key:
            raise ValueError("DeepL Auth key is required")
        self.deepl_auth_key = _clean_string(self.deepl_auth_key)


GUI_PASSWORD_FIELDS.append("deepl_auth_key")

# for openai compatibility translator
# You only need to add the corresponding configuration class
# and return the OpenAISettings instance using the transform method.


class OllamaSettings(BaseModel):
    """Ollama API settings"""

    translate_engine_type: Literal["Ollama"] = Field(default="Ollama")
    support_llm: Literal["yes", "no"] = Field(
        default="yes", description="Whether the translator supports LLM"
    )

    ollama_model: str = Field(default="gemma2", description="Ollama model to use")
    ollama_host: str | None = Field(
        default="http://localhost:11434", description="Ollama host"
    )
    ollama_path: str | None = Field(
        default=None,
        description="Path to ollama.exe or its install folder. Prepended to PATH for this process only; never hardcoded.",
    )
    num_predict: int | None = Field(
        default=2000, description="The max number of token to predict."
    )

    def validate_settings(self) -> None:
        if not self.ollama_host:
            raise ValueError("Ollama host is required")
        self.ollama_host = _clean_string(self.ollama_host)
        self.ollama_model = _clean_string(self.ollama_model)
        if self.ollama_path:
            self.ollama_path = _clean_string(self.ollama_path)
            from pathlib import Path as _Path

            if not _Path(self.ollama_path).exists():
                raise ValueError(f"Ollama path does not exist: {self.ollama_path}")


GUI_SENSITIVE_FIELDS.append("ollama_host")


class OpenAICompatibleSettings(BaseModel):
    """OpenAICompatible settings"""

    translate_engine_type: Literal["OpenAICompatible"] = Field(
        default="OpenAICompatible"
    )
    support_llm: Literal["yes", "no"] = Field(
        default="yes", description="Whether the translator supports LLM"
    )

    openai_compatible_model: str = Field(
        default="gpt-4o-mini", description="OpenAI Compatible model to use"
    )
    openai_compatible_base_url: str | None = Field(
        default=None, description="Base URL for OpenAI Compatible service"
    )
    openai_compatible_api_key: str | None = Field(
        default=None, description="API key for OpenAI Compatible service"
    )
    openai_compatible_timeout: str | None = Field(
        default=None, description="Timeout (seconds) for OpenAI Compatible service"
    )
    openai_compatible_temperature: str | None = Field(
        default=None, description="Temperature for OpenAI Compatible service"
    )
    openai_compatible_reasoning_effort: str | None = Field(
        default=None,
        description="Reasoning effort for OpenAI Compatible service (minimal/low/medium/high)",
    )
    openai_compatible_send_temperature: bool | None = Field(
        default=None, description="Send temperature to OpenAI Compatible service"
    )
    openai_compatible_send_reasoning_effort: bool | None = Field(
        default=None, description="Send reasoning effort to OpenAI Compatible service"
    )
    openai_compatible_enable_json_mode: bool | None = Field(
        default=None, description="Enable JSON mode for OpenAI Compatible service"
    )

    def validate_settings(self) -> None:
        if not self.openai_compatible_api_key:
            raise ValueError("OpenAI Compatible API key is required")
        if not self.openai_compatible_base_url:
            raise ValueError("OpenAI Compatible base URL is required")
        if not self.openai_compatible_model:
            raise ValueError("OpenAI Compatible model is required")
        self.openai_compatible_api_key = _clean_string(self.openai_compatible_api_key)
        self.openai_compatible_base_url = _clean_url(self.openai_compatible_base_url)
        self.openai_compatible_model = _clean_string(self.openai_compatible_model)
        self.openai_compatible_timeout = _check_if_positive_float(
            _clean_string(self.openai_compatible_timeout), field="Timeout"
        )
        self.openai_compatible_temperature = _clean_string(
            self.openai_compatible_temperature
        )
        self.openai_compatible_reasoning_effort = _clean_string(
            self.openai_compatible_reasoning_effort
        )
        if self.openai_compatible_send_temperature:
            if not self.openai_compatible_temperature:
                raise ValueError(
                    "Temperature is required when send temperature is enabled"
                )
            try:
                float(self.openai_compatible_temperature)
            except ValueError as e:
                raise ValueError("Temperature must be a float") from e
        if (
            self.openai_compatible_send_reasoning_effort
            and not self.openai_compatible_reasoning_effort
        ):
            raise ValueError(
                "Reasoning effort is required when send reasoning effort is enabled"
            )

    def transform(self) -> OpenAISettings:
        return OpenAISettings(
            openai_model=self.openai_compatible_model,
            openai_api_key=self.openai_compatible_api_key,
            openai_base_url=self.openai_compatible_base_url,
            openai_timeout=self.openai_compatible_timeout,
            openai_temperature=self.openai_compatible_temperature,
            openai_reasoning_effort=self.openai_compatible_reasoning_effort,
            openai_send_temprature=self.openai_compatible_send_temperature,
            openai_send_reasoning_effort=self.openai_compatible_send_reasoning_effort,
            openai_enable_json_mode=self.openai_compatible_enable_json_mode,
        )


GUI_PASSWORD_FIELDS.append("openai_compatible_api_key")
GUI_SENSITIVE_FIELDS.append("openai_compatible_base_url")


## Please add the translator configuration class above this location.

# 所有翻译引擎
TRANSLATION_ENGINE_SETTING_TYPE: TypeAlias = (
    OpenAISettings
    | BingSettings
    | GoogleSettings
    | GeminiSettings
    | DeepLSettings
    | OllamaSettings
    | OpenAICompatibleSettings
)

# 不支持的翻译引擎
NOT_SUPPORTED_TRANSLATION_ENGINE_SETTING_TYPE: TypeAlias = NoneType

# 默认翻译引擎
_DEFAULT_TRANSLATION_ENGINE = GoogleSettings
assert len(_DEFAULT_TRANSLATION_ENGINE.model_fields) <= 3, (
    "Default translation engine cannot have detail settings"
)

# The following is magic code,
# if you need to modify it,
# please contact the maintainer!

GUI_SENSITIVE_FIELDS.extend(GUI_PASSWORD_FIELDS)


@dataclass
class TranslationEngineMetadata:
    translate_engine_type: str
    cli_flag_name: str
    cli_detail_field_name: str | None
    setting_model_type: type[BaseModel]
    support_llm: bool

    def __init__(
        self,
        setting_model_type: type[BaseModel],
    ) -> None:
        self.translate_engine_type = setting_model_type.model_fields[
            "translate_engine_type"
        ].default
        self.cli_flag_name = self.translate_engine_type.lower()
        self.cli_detail_field_name = self.cli_flag_name + "_detail"
        self.setting_model_type = setting_model_type
        if len(setting_model_type.model_fields) == 1:
            self.cli_detail_field_name = None
        self.support_llm = (
            (sl := setting_model_type.model_fields.get("support_llm", None))
            and sl.default == "yes"
        ) or False


args = typing.get_args(TRANSLATION_ENGINE_SETTING_TYPE)

TRANSLATION_ENGINE_METADATA = [
    TranslationEngineMetadata(
        setting_model_type=arg,
    )
    for arg in args
]

TRANSLATION_ENGINE_METADATA_MAP = {
    metadata.translate_engine_type: metadata for metadata in TRANSLATION_ENGINE_METADATA
}


# auto check duplicate translation engine metadata
assert len(TRANSLATION_ENGINE_METADATA_MAP) == len(TRANSLATION_ENGINE_METADATA), (
    "Duplicate translation engine metadata"
)

# auto check duplicate cli flag name and cli detail field name
dedup_set = set()
for metadata in TRANSLATION_ENGINE_METADATA:
    if metadata.cli_flag_name in dedup_set:
        raise ValueError(f"Duplicate cli flag name: {metadata.cli_flag_name}")
    dedup_set.add(metadata.cli_flag_name)
    if metadata.cli_detail_field_name and metadata.cli_detail_field_name in dedup_set:
        raise ValueError(
            f"Duplicate cli detail field name: {metadata.cli_detail_field_name}"
        )
    dedup_set.add(metadata.cli_detail_field_name)
del dedup_set


_TERM_EXTRACTION_ENGINE_SETTING_TYPE: type[BaseModel] | None = None
for metadata in TRANSLATION_ENGINE_METADATA:
    if not metadata.support_llm:
        continue
    if _TERM_EXTRACTION_ENGINE_SETTING_TYPE is None:
        _TERM_EXTRACTION_ENGINE_SETTING_TYPE = metadata.setting_model_type
    else:
        _TERM_EXTRACTION_ENGINE_SETTING_TYPE = (
            _TERM_EXTRACTION_ENGINE_SETTING_TYPE | metadata.setting_model_type
        )

assert _TERM_EXTRACTION_ENGINE_SETTING_TYPE is not None, (
    "No LLM-capable translation engines configured"
)

# 术语提取引擎：仅包含 support_llm == \"yes\" 的翻译引擎设置类型
TERM_EXTRACTION_ENGINE_SETTING_TYPE: TypeAlias = _TERM_EXTRACTION_ENGINE_SETTING_TYPE


def _build_term_setting_model(
    setting_model_type: type[BaseModel],
) -> type[BaseModel]:
    """Dynamically build a term-extraction settings model with prefixed fields."""
    fields: dict[str, tuple[typing.Any, Field]] = {}
    base_to_term_field_map: dict[str, str] = {}

    for name, model_field in setting_model_type.model_fields.items():
        # Keep discriminator-related fields unchanged
        if name in ("translate_engine_type", "support_llm"):
            new_name = name
        else:
            new_name = f"term_{name}"

        base_to_term_field_map[name] = new_name

        fields[new_name] = (
            model_field.annotation,
            Field(
                default=model_field.default,
                description=model_field.description,
                default_factory=model_field.default_factory,
                alias=model_field.alias,
                discriminator=model_field.discriminator,
            ),
        )

    term_model_name = f"Term{setting_model_type.__name__}"
    TermModel = create_model(term_model_name, **fields)  # type: ignore[arg-type]  # noqa: N806

    # Set a meaningful docstring for the dynamically created term settings model
    # so that inspect.getdoc(TermModel) returns helpful information in CLI help.
    base_doc = getdoc(setting_model_type) or setting_model_type.__doc__ or ""
    if base_doc:
        TermModel.__doc__ = f"Term settings based on: {base_doc}"
    else:
        TermModel.__doc__ = (
            "Term settings model based on the base engine settings model."
        )

    def to_base_settings(self) -> BaseModel:
        """Convert term settings back to the base engine settings model."""
        data: dict[str, typing.Any] = {}
        for base_name, term_name in base_to_term_field_map.items():
            data[base_name] = getattr(self, term_name)
        return setting_model_type(**data)

    TermModel.to_base_settings = to_base_settings  # type: ignore[attr-defined]
    return TermModel


@dataclass
class TermTranslationEngineMetadata:
    translate_engine_type: str
    cli_flag_name: str
    cli_detail_field_name: str | None
    term_setting_model_type: type[BaseModel]


TERM_EXTRACTION_ENGINE_METADATA: list[TermTranslationEngineMetadata] = []

for metadata in TRANSLATION_ENGINE_METADATA:
    if not metadata.support_llm:
        continue
    term_setting_model_type = _build_term_setting_model(metadata.setting_model_type)
    TERM_EXTRACTION_ENGINE_METADATA.append(
        TermTranslationEngineMetadata(
            translate_engine_type=metadata.translate_engine_type,
            cli_flag_name=metadata.cli_flag_name,
            cli_detail_field_name=metadata.cli_detail_field_name,
            term_setting_model_type=term_setting_model_type,
        )
    )

TERM_EXTRACTION_ENGINE_METADATA_MAP = {
    metadata.translate_engine_type: metadata
    for metadata in TERM_EXTRACTION_ENGINE_METADATA
}


DEFAULT_TRANSLATION_ENGINE_METADATA = TRANSLATION_ENGINE_METADATA_MAP[
    _DEFAULT_TRANSLATION_ENGINE.model_fields["translate_engine_type"].default
]

if __name__ == "__main__":
    print(TRANSLATION_ENGINE_METADATA_MAP)
