import asyncio
import logging
import logging.handlers
import multiprocessing
import multiprocessing.connection
import multiprocessing.queues
import queue
import threading
import traceback
from collections.abc import AsyncGenerator
from functools import partial
from logging.handlers import QueueHandler
from pathlib import Path

from babeldoc.format.pdf.high_level import async_translate as babeldoc_translate
from babeldoc.format.pdf.translation_config import TranslationConfig as BabelDOCConfig
from babeldoc.format.pdf.translation_config import (
    WatermarkOutputMode as BabelDOCWatermarkMode,
)
from babeldoc.glossary import Glossary
from babeldoc.main import create_progress_handler
from rich.logging import RichHandler

from vipdftranslate.config.model import SettingsModel
from vipdftranslate.guard import PdfRejectedError
from vipdftranslate.guard import public_error
from vipdftranslate.guard import validate_pdf_file
from vipdftranslate.render.flow_renderer import async_translate_flow
from vipdftranslate.translator import get_term_translator
from vipdftranslate.translator import get_translator
from vipdftranslate.utils import asynchronize


# Custom exception classes for structured error handling
class TranslationError(Exception):
    """Base class for all translation-related errors."""

    def __reduce__(self):
        """Support for pickling the exception when passing between processes."""
        return self.__class__, (str(self),)


class BabeldocError(TranslationError):
    """Error originating from the babeldoc library."""

    def __init__(self, message, original_error=None):
        super().__init__(message)
        self.original_error = original_error

    def __reduce__(self):
        """Support for pickling the exception when passing between processes."""
        return self.__class__, (str(self), self.original_error)

    def __str__(self):
        if self.original_error:
            return f"{super().__str__()} - Original error: {self.original_error}"
        return super().__str__()


class SubprocessError(TranslationError):
    """Error occurring in the translation subprocess outside of babeldoc."""

    def __init__(self, message, traceback_str=None):
        self.raw_message = message
        super().__init__(message)
        self.traceback_str = traceback_str

    def __reduce__(self):
        """Support for pickling the exception when passing between processes."""
        return (self.__class__, (self.raw_message, self.traceback_str))

    def __str__(self):
        if self.traceback_str:
            return f"{super().__str__()}\nTraceback: {self.traceback_str}"
        return super().__str__()


class IPCError(TranslationError):
    """Error in inter-process communication."""

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details

    def __reduce__(self):
        """Support for pickling the exception when passing between processes."""
        return self.__class__, (str(self), self.details)

    def __str__(self):
        if self.details:
            return f"{super().__str__()} - Details: {self.details}"
        return super().__str__()


class SubprocessCrashError(TranslationError):
    """Error occurring when the subprocess crashes unexpectedly."""

    def __init__(self, message, exit_code=None):
        super().__init__(message)
        self.exit_code = exit_code

    def __reduce__(self):
        """Support for pickling the exception when passing between processes."""
        return self.__class__, (str(self), self.exit_code)

    def __str__(self):
        if self.exit_code is not None:
            return f"{super().__str__()} (exit code: {self.exit_code})"
        return super().__str__()


logger = logging.getLogger(__name__)


def _translate_wrapper(
    settings: SettingsModel,
    file: Path,
    pipe_progress_send: multiprocessing.connection.Connection,
    pipe_cancel_message_recv: multiprocessing.connection.Connection,
    logger_queue: multiprocessing.Queue,
):
    logger = logging.getLogger(__name__)
    cancel_event = threading.Event()
    pipeline_done = threading.Event()
    try:
        logging.getLogger("asyncio").setLevel(logging.WARNING)
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("openai").setLevel(logging.WARNING)
        logging.getLogger("pdfminer").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        logging.getLogger("peewee").setLevel(logging.WARNING)

        queue_handler = QueueHandler(logger_queue)
        logging.basicConfig(level=logging.INFO, handlers=[queue_handler])

        config = create_babeldoc_config(settings, file)

        # Flow Mode (plan v1.2 section 2.5): replace the typesetting/rendering
        # stage with the ViPDFTranslate flow renderer; parsing/translation
        # stages are reused unchanged.
        use_flow = getattr(settings.translation, "layout_mode", "strict") == "flow"
        translate_pipeline = async_translate_flow if use_flow else babeldoc_translate

        def cancel_recv_thread():
            try:
                msg = pipe_cancel_message_recv.recv()
            except (EOFError, OSError, BrokenPipeError):
                return
            except Exception as e:
                logger.debug("cancel pipe closed: %s", e)
                return
            # Windows may deliver a non-True value when the parent closes the
            # pipe after a normal finish. Only an explicit True is a real abort.
            if msg is not True or pipeline_done.is_set():
                return
            logger.debug("Cancel signal received in subprocess")
            cancel_event.set()
            config.cancel_translation()

        cancel_t = threading.Thread(target=cancel_recv_thread, daemon=True)
        cancel_t.start()

        async def translate_wrapper_async():
            try:
                async for event in translate_pipeline(config):
                    logger.debug(f"sub process generate event: {event}")
                    if event["type"] == "error":
                        # Convert babeldoc error to structured exception
                        error_msg = str(event.get("error", "Unknown babeldoc error"))
                        error = BabeldocError(
                            message=f"Babeldoc translation error: {error_msg}",
                            original_error=error_msg,
                        )
                        pipe_progress_send.send(error)
                        break
                    # Send normal progress events as before
                    if event["type"] == "finish":
                        # Extract token usage
                        token_usage = {}

                        # Main translator
                        if hasattr(config.translator, "token_count"):
                            token_usage["main"] = {
                                "total": config.translator.token_count.value
                                if hasattr(config.translator, "token_count")
                                else 0,
                                "prompt": config.translator.prompt_token_count.value
                                if hasattr(config.translator, "prompt_token_count")
                                else 0,
                                "completion": config.translator.completion_token_count.value
                                if hasattr(config.translator, "completion_token_count")
                                else 0,
                                "cache_hit_prompt": config.translator.cache_hit_prompt_token_count.value
                                if hasattr(
                                    config.translator, "cache_hit_prompt_token_count"
                                )
                                else 0,
                            }

                        # Term extraction translator
                        if (
                            hasattr(config.term_extraction_translator, "token_count")
                            and config.term_extraction_translator != config.translator
                        ):
                            token_usage["term"] = {
                                "total": config.term_extraction_translator.token_count.value
                                if hasattr(
                                    config.term_extraction_translator, "token_count"
                                )
                                else 0,
                                "prompt": config.term_extraction_translator.prompt_token_count.value
                                if hasattr(
                                    config.term_extraction_translator,
                                    "prompt_token_count",
                                )
                                else 0,
                                "completion": config.term_extraction_translator.completion_token_count.value
                                if hasattr(
                                    config.term_extraction_translator,
                                    "completion_token_count",
                                )
                                else 0,
                                "cache_hit_prompt": config.term_extraction_translator.cache_hit_prompt_token_count.value
                                if hasattr(
                                    config.term_extraction_translator,
                                    "cache_hit_prompt_token_count",
                                )
                                else 0,
                            }
                        elif config.term_extraction_token_usage:
                            token_usage["term"] = {
                                "total": config.term_extraction_token_usage[
                                    "total_tokens"
                                ],
                                "prompt": config.term_extraction_token_usage[
                                    "prompt_tokens"
                                ],
                                "completion": config.term_extraction_token_usage[
                                    "completion_tokens"
                                ],
                                "cache_hit_prompt": config.term_extraction_token_usage[
                                    "cache_hit_prompt_tokens"
                                ],
                            }
                            if sum(token_usage["term"].values()) == 0:
                                token_usage.pop("term")
                        if (
                            "main" in token_usage
                            and "term" in token_usage
                            and config.term_extraction_translator
                            and config.term_extraction_translator == config.translator
                        ):
                            # 如果术语翻译器和主翻译器是同一个实例，避免重复计算
                            term_usage = token_usage["term"]
                            main_usage = token_usage["main"]
                            main_usage["total"] -= term_usage["total"]
                            main_usage["prompt"] -= term_usage["prompt"]
                            main_usage["completion"] -= term_usage["completion"]
                            main_usage["cache_hit_prompt"] -= term_usage[
                                "cache_hit_prompt"
                            ]

                        event["token_usage"] = token_usage
                        pipeline_done.set()
                        pipe_progress_send.send(event)
                        break
                    pipe_progress_send.send(event)
            except Exception as e:
                # Capture non-babeldoc errors during translation
                tb_str = traceback.format_exc()
                if not cancel_event.is_set():
                    logger.error(f"Error in translate_wrapper_async: {e}\n{tb_str}")
                error = SubprocessError(
                    message=f"Error during translation process: {e}",
                    traceback_str=tb_str,
                )
                try:
                    pipe_progress_send.send(error)
                except Exception as pipe_err:
                    if not cancel_event.is_set():
                        logger.error(f"Failed to send error through pipe: {pipe_err}")

        # Run the async translation in the subprocess's event loop
        try:
            asyncio.run(translate_wrapper_async())
        except Exception as e:
            # Capture errors that might occur outside the async context
            tb_str = traceback.format_exc()
            if not cancel_event.is_set():
                logger.error(f"Error running async translation: {e}\n{tb_str}")
            error = SubprocessError(
                message=f"Failed to run translation process: {e}", traceback_str=tb_str
            )
            try:
                pipe_progress_send.send(error)
            except Exception as pipe_err:
                if not cancel_event.is_set():
                    logger.error(f"Failed to send error through pipe: {pipe_err}")
    except Exception as e:
        # Capture any errors during setup or initialization
        tb_str = traceback.format_exc()
        logger.error(f"Subprocess initialization error: {e}\n{tb_str}")
        try:
            error = SubprocessError(
                message=f"Translation subprocess initialization error: {e}",
                traceback_str=tb_str,
            )
            pipe_progress_send.send(error)
        except Exception as pipe_err:
            if not cancel_event.is_set():
                logger.error(f"Failed to send error through pipe: {pipe_err}")
    finally:
        pipeline_done.set()
        logger.debug("sub process send close")
        try:
            pipe_progress_send.send(None)
            pipe_progress_send.close()
            logger.debug("sub process close pipe progress send")
        except (OSError, BrokenPipeError) as e:
            logger.debug("progress pipe already closed: %s", e)
        except Exception as e:
            logger.debug("Error closing progress pipe: %s", e)

        try:
            logging.getLogger().removeHandler(queue_handler)
            logging.getLogger().addHandler(RichHandler())
            logger_queue.put(None)
            logger_queue.close()
        except Exception as e:
            if not cancel_event.is_set():
                logger.error(f"Error closing logger queue: {e}")


async def _translate_in_subprocess(
    settings: SettingsModel,
    file: Path,
):
    # 30 minutes timeout
    cb = asynchronize.AsyncCallback(timeout=30 * 60)

    (pipe_progress_recv, pipe_progress_send) = multiprocessing.Pipe(duplex=False)
    (pipe_cancel_message_recv, pipe_cancel_message_send) = multiprocessing.Pipe(
        duplex=False
    )
    logger_queue = multiprocessing.Queue()
    cancel_event = threading.Event()

    def recv_thread():
        while True:
            if cancel_event.is_set():
                break
            try:
                event = pipe_progress_recv.recv()
                if event is None:
                    logger.debug("recv none event")
                    cb.finished_callback_without_args()
                    break

                # Handle different types of messages from the subprocess
                if isinstance(event, TranslationError):
                    # Received a structured error object
                    logger.error(f"Received error from subprocess: {event}")
                    cb.error_callback(event)
                    break
                elif isinstance(event, dict):
                    # Process normal progress events
                    cb.step_callback(event)
                else:
                    # Unexpected message type
                    logger.warning(
                        f"Unexpected message type from subprocess: {type(event)}"
                    )
                    error = IPCError(f"Unexpected message type: {type(event)}")
                    cb.error_callback(error)
                    break
            except EOFError:
                logger.debug("recv eof error")
                if not cb.is_finished() and not cb.has_error():
                    error = IPCError("Connection to subprocess was closed unexpectedly")
                    cb.error_callback(error)
                break
            except (OSError, BrokenPipeError) as e:
                logger.debug("progress recv pipe closed: %s", e)
                if not cb.is_finished() and not cb.has_error():
                    error = IPCError(f"IPC error: {e}", details=str(e))
                    cb.error_callback(error)
                break
            except Exception as e:
                if not cancel_event.is_set() and not cb.is_finished():
                    logger.error(f"Error receiving event: {e}")
                    error = IPCError(f"IPC error: {e}", details=str(e))
                    cb.error_callback(error)
                break

    def log_thread():
        while True:
            try:
                record = logger_queue.get()
                if record is None:
                    logger.info("Listener stopped.")
                    break
                logger.handle(record)
            except KeyboardInterrupt:
                logger.info("Listener stopped.")
                break
            except queue.Empty:
                logger.info("Listener stopped.")
                break
            except Exception:
                logger.error("Failure in listener_process")
                break

    recv_t = threading.Thread(target=recv_thread)
    recv_t.start()
    log_t = threading.Thread(target=log_thread)
    log_t.start()

    translate_process = multiprocessing.Process(
        target=_translate_wrapper,
        args=(
            settings,
            file,
            pipe_progress_send,
            pipe_cancel_message_recv,
            logger_queue,
        ),
    )
    translate_process.start()
    cancel_flag = False
    try:
        async for event in cb:
            # Check for errors before yielding events
            if cb.has_error():
                # Let AsyncCallback.__anext__ raise the error
                # This will break out of the loop
                break
            yield event.args[0]
    except asyncio.CancelledError:
        cancel_flag = True
        logger.info("Process Translation cancelled")
        raise
    except KeyboardInterrupt:
        cancel_flag = True
        logger.info("KeyboardInterrupt received in main process")
    finally:
        # Only signal BabelDOC cancel on a real abort. Closing pipes or
        # sending None on the child's write end races Windows (WinError 232)
        # and can log a false "Translation canceled" after 98 Google calls.
        if cancel_flag:
            logger.debug("send cancel message")
            try:
                pipe_cancel_message_send.send(True)
            except (OSError, BrokenPipeError) as e:
                logger.debug(f"Failed to send cancel message: {e}")

        logger.debug("set cancel event")
        cancel_event.set()

        join_timeout = 2 if cancel_flag else 30
        translate_process.join(timeout=join_timeout)
        logger.debug("join translate process")
        if translate_process.is_alive() and cancel_flag:
            logger.info("Translate process did not finish in time, terminate it")
            translate_process.terminate()
            translate_process.join(timeout=1)
        elif translate_process.is_alive():
            translate_process.join(timeout=15)
        if translate_process.is_alive():
            logger.info("Translate process did not finish in time, killing it")
            try:
                translate_process.kill()
                translate_process.join(timeout=1)
                logger.info("Translate process killed")
            except Exception as e:
                logger.exception(f"Error killing translate process: {e}")

        try:
            pipe_cancel_message_send.close()
        except Exception as e:
            logger.debug(f"Failed to close pipe_cancel_message_send: {e}")
        try:
            pipe_progress_recv.close()
        except Exception as e:
            logger.debug(f"Failed to close pipe_progress_recv: {e}")

        # 等待接收线程，使用超时防止卡住
        logger.debug("join recv thread")
        recv_t.join(timeout=2)
        if recv_t.is_alive():
            logger.warning("Recv thread did not finish in time")

        # 等待日志线程，使用超时防止卡住
        log_t.join(timeout=1)
        if log_t.is_alive():
            logger.warning("Log thread did not finish in time")

        # 尝试关闭日志队列
        try:
            logger_queue.put(None)
            logger_queue.close()
        except Exception as e:
            logger.debug(f"Failed to close logger_queue: {e}")

        logger.debug("translate process exit code: %s", translate_process.exitcode)
        if not cancel_flag:
            # Check if the process crashed but no error was captured through IPC
            if translate_process.exitcode not in (0, None) and not cb.has_error():
                error = SubprocessCrashError(
                    f"Translation subprocess crashed with exit code {translate_process.exitcode}",
                    exit_code=translate_process.exitcode,
                )
                # We need to raise the error as we're outside the async for loop now
                raise error
            elif cb.has_error():
                # If we have a stored error but haven't raised it yet (exited the loop normally)
                # re-raise it now
                # Note: In most cases, this won't execute because the error would already have been
                # raised by AsyncCallback.__anext__
                raise cb.error


def _get_glossaries(settings: SettingsModel) -> list[Glossary] | None:
    glossaries = []
    if not settings.translation.glossaries:
        return None
    for file in settings.translation.glossaries.split(","):
        path = Path(file.strip())
        try:
            glossaries.append(
                Glossary.from_csv(path, target_lang_out=settings.translation.lang_out)
            )
        except Exception as e:
            raise ValueError(
                f"Glossary CSV không hợp lệ: {path.name}. "
                "Cần header source,target,tgt_lng (UTF-8)."
            ) from e
    return glossaries


def create_babeldoc_config(settings: SettingsModel, file: Path) -> BabelDOCConfig:
    if not isinstance(settings, SettingsModel):
        raise ValueError(f"{type(settings)} is not SettingsModel")
    translator = get_translator(settings)
    if translator is None:
        raise ValueError("No translator found")

    if (
        settings.term_extraction_engine_settings == settings.translate_engine_settings
        and settings.translation.term_qps == settings.translation.qps
    ):
        term_extraction_translator = translator
        if recommended_qps := getattr(
            translator, "vipdftranslate_recommended_qps", None
        ):
            settings.translation.term_qps = recommended_qps
            logger.info(f"Updated term qps to {recommended_qps}")
        if recommended_pool_max_workers := getattr(
            translator, "vipdftranslate_recommended_pool_max_workers", None
        ):
            settings.translation.term_pool_max_workers = recommended_pool_max_workers
            logger.info(
                f"Updated term pool max workers to {recommended_pool_max_workers}"
            )
    else:
        term_extraction_translator = get_term_translator(settings)

    # 设置分割策略
    split_strategy = None
    if settings.pdf.max_pages_per_part:
        split_strategy = BabelDOCConfig.create_max_pages_per_part_split_strategy(
            settings.pdf.max_pages_per_part
        )

    # 设置水印模式
    watermark_output_mode_maps = {
        "no_watermark": BabelDOCWatermarkMode.NoWatermark,
        "both": BabelDOCWatermarkMode.Both,
        "watermarked": BabelDOCWatermarkMode.Watermarked,
    }

    watermark_output_mode = settings.pdf.watermark_output_mode

    watermark_mode = watermark_output_mode_maps.get(
        watermark_output_mode, BabelDOCWatermarkMode.Watermarked
    )

    # BabelDOC 0.6 removed the legacy OCR table model from the translation
    # pipeline.  Passing RapidOCRModel here would only trigger a deprecation
    # warning and cannot restore table structure; the active graphic/IR path
    # is enabled by default through ``enable_graphic_element_process``.
    table_model = None
    if settings.pdf.translate_table_text:
        logger.warning(
            "pdf.translate_table_text is deprecated with BabelDOC 0.6.4; "
            "native table/graphic preservation remains enabled"
        )

    babeldoc_config = BabelDOCConfig(
        input_file=file,
        font=None,
        pages=settings.pdf.pages,
        output_dir=settings.translation.output,
        doc_layout_model=None,
        translator=translator,
        debug=settings.basic.debug,
        lang_in=settings.translation.lang_in,
        lang_out=settings.translation.lang_out,
        no_dual=settings.pdf.no_dual,
        no_mono=settings.pdf.no_mono,
        qps=settings.translation.qps,
        # 传递原来缺失的参数
        formular_font_pattern=settings.pdf.formular_font_pattern,
        formular_char_pattern=settings.pdf.formular_char_pattern,
        split_short_lines=settings.pdf.split_short_lines,
        short_line_split_factor=settings.pdf.short_line_split_factor,
        disable_rich_text_translate=settings.pdf.disable_rich_text_translate,
        dual_translate_first=settings.pdf.dual_translate_first,
        enhance_compatibility=settings.pdf.enhance_compatibility,
        use_alternating_pages_dual=settings.pdf.use_alternating_pages_dual,
        watermark_output_mode=watermark_mode,
        min_text_length=settings.translation.min_text_length,
        report_interval=settings.report_interval,
        skip_clean=settings.pdf.skip_clean,
        # 添加分割策略
        split_strategy=split_strategy,
        # BabelDOC 0.6.4 keeps this deprecated argument for compatibility but
        # ignores it; table/graphic elements are handled by the native parser.
        table_model=table_model,
        skip_scanned_detection=settings.pdf.skip_scanned_detection,
        ocr_workaround=settings.pdf.ocr_workaround,
        custom_system_prompt=settings.translation.custom_system_prompt,
        glossaries=_get_glossaries(settings),
        auto_enable_ocr_workaround=settings.pdf.auto_enable_ocr_workaround,
        pool_max_workers=settings.translation.pool_max_workers,
        auto_extract_glossary=not settings.translation.no_auto_extract_glossary,
        primary_font_family=settings.translation.primary_font_family,
        only_include_translated_page=settings.pdf.only_include_translated_page,
        # BabelDOC layout/graphic preservation options
        add_formula_placehold_hint=settings.pdf.add_formula_placehold_hint,
        enable_graphic_element_process=settings.pdf.enable_graphic_element_process,
        skip_form_render=settings.pdf.skip_form_render,
        skip_curve_render=settings.pdf.skip_curve_render,
        merge_alternating_line_numbers=not settings.pdf.no_merge_alternating_line_numbers,
        # Never remove drawing lines by default: they commonly encode table
        # rules and figure details.  Keep the old ``no_remove`` switch as a
        # backwards-compatible hard safety override.
        remove_non_formula_lines=(
            settings.pdf.remove_non_formula_lines
            and not settings.pdf.no_remove_non_formula_lines
        ),
        non_formula_line_iou_threshold=settings.pdf.non_formula_line_iou_threshold,
        figure_table_protection_threshold=settings.pdf.figure_table_protection_threshold,
        skip_formula_offset_calculation=settings.pdf.skip_formula_offset_calculation,
        # Term extraction translator (can be different from main translator)
        term_extraction_translator=term_extraction_translator,
        term_pool_max_workers=settings.translation.term_pool_max_workers,
    )
    # Extra ViPDFTranslate flag; BabelDOC ignores unknown attributes.
    try:
        babeldoc_config.vipdf_export_docx = bool(
            getattr(settings.pdf, "export_docx", False)
        )
    except Exception:  # noqa: BLE001
        pass
    return babeldoc_config


async def do_translate_async_stream(
    settings: SettingsModel, file: Path | str
) -> AsyncGenerator[dict, None]:
    settings.validate_settings()
    if isinstance(file, str):
        file = Path(file)

    if settings.basic.input_files and len(settings.basic.input_files):
        logger.warning(
            "settings.basic.input_files is for cli & config, "
            "vipdftranslate.highlevel.do_translate_async_stream will ignore this field "
            "and only translate the file pointed to by the file parameter."
        )

    if not file.exists():
        raise FileNotFoundError(f"file {file} not found")

    try:
        validate_pdf_file(file)
    except PdfRejectedError as e:
        yield {
            "type": "error",
            "error": str(e),
            "error_type": "PdfRejectedError",
        }
        raise

    # 开始翻译
    use_flow = getattr(settings.translation, "layout_mode", "strict") == "flow"
    pipeline = async_translate_flow if use_flow else babeldoc_translate
    translate_func = partial(_translate_in_subprocess, settings, file)

    if settings.basic.debug:
        babeldoc_config = create_babeldoc_config(settings, file)
        logger.debug("debug mode, translate in main process")
        translate_func = partial(pipeline, translation_config=babeldoc_config)
    else:
        logger.info("translate in subprocess")

    try:
        async for event in translate_func():
            yield event
            if settings.basic.debug:
                logger.debug(event)
            if event["type"] == "finish":
                break
    except TranslationError as e:
        # Log and re-raise structured errors
        logger.error(f"Translation error: {e}")
        if isinstance(e, BabeldocError) and e.original_error:
            logger.error(f"Original babeldoc error: {e.original_error}")
        elif isinstance(e, SubprocessError) and e.traceback_str:
            logger.error(f"Subprocess traceback: {e.traceback_str}")
        raw = e.raw_message if isinstance(e, SubprocessError) else str(e)
        error_event = {
            "type": "error",
            "error": public_error(
                e if not isinstance(e, SubprocessError) else Exception(raw)
            ),
            "error_type": e.__class__.__name__,
        }
        yield error_event
        raise


async def do_translate_file_async(
    settings: SettingsModel, ignore_error: bool = False
) -> int:
    rich_pbar_config = BabelDOCConfig(
        translator=None,
        lang_in=None,
        lang_out=None,
        input_file=None,
        font=None,
        pages=None,
        output_dir=None,
        doc_layout_model=1,
        use_rich_pbar=True,
    )
    progress_context, progress_handler = create_progress_handler(rich_pbar_config)
    input_files = settings.basic.input_files
    if not input_files:
        raise ValueError("Cần ít nhất một file PDF.")
    settings.basic.input_files = set()

    error_count = 0

    for file in input_files:
        logger.info(f"translate file: {file}")
        # 开始翻译
        with progress_context:
            try:
                async for event in do_translate_async_stream(settings, file):
                    progress_handler(event)
                    if settings.basic.debug:
                        logger.debug(event)
                    if event["type"] == "finish":
                        result = event["translate_result"]
                        logger.info("Translation Result:")
                        logger.info(f"  Original PDF: {result.original_pdf_path}")
                        logger.info(f"  Time Cost: {result.total_seconds:.2f}s")
                        logger.info(f"  Mono PDF: {result.mono_pdf_path or 'None'}")
                        logger.info(f"  Dual PDF: {result.dual_pdf_path or 'None'}")

                        token_usage = event.get("token_usage", {})
                        if token_usage:
                            logger.info("Token Usage:")
                            total_usage = {
                                "total": 0,
                                "prompt": 0,
                                "cache_hit_prompt": 0,
                                "completion": 0,
                            }
                            if "main" in token_usage:
                                main_usage = token_usage["main"]
                                logger.info(
                                    f"  Main Translator: Total {main_usage['total']}, Prompt {main_usage['prompt']}, Cache Hit Prompt {main_usage['cache_hit_prompt']}, Completion {main_usage['completion']}"
                                )
                                total_usage["total"] += main_usage["total"]
                                total_usage["prompt"] += main_usage["prompt"]
                                total_usage["cache_hit_prompt"] += main_usage[
                                    "cache_hit_prompt"
                                ]
                                total_usage["completion"] += main_usage["completion"]
                            if "term" in token_usage:
                                term_usage = token_usage["term"]
                                logger.info(
                                    f"  Term Translator: Total {term_usage['total']}, Prompt {term_usage['prompt']}, Cache Hit Prompt {term_usage['cache_hit_prompt']}, Completion {term_usage['completion']}"
                                )
                                total_usage["total"] += term_usage["total"]
                                total_usage["prompt"] += term_usage["prompt"]
                                total_usage["cache_hit_prompt"] += term_usage[
                                    "cache_hit_prompt"
                                ]
                                total_usage["completion"] += term_usage["completion"]
                            logger.info(
                                f"  Total Token Usage: Total {total_usage['total']}, Prompt {total_usage['prompt']}, Cache Hit Prompt {total_usage['cache_hit_prompt']}, Completion {total_usage['completion']}"
                            )
                        break
                    if event["type"] == "error":
                        error_msg = event.get("error", "Unknown error")
                        error_type = event.get("error_type", "UnknownError")
                        details = event.get("details", "")

                        logger.error(f"Error translating file {file}: {error_msg}")
                        logger.error(f"Error type: {error_type}")
                        if details:
                            logger.error(f"Error details: {details}")

                        error_count += 1
                        if not ignore_error:
                            raise RuntimeError(f"Translation error: {error_msg}")
                        break
            except TranslationError as e:
                # Already logged in do_translate_async_stream
                error_count += 1
                if not ignore_error:
                    raise
            except Exception as e:
                logger.error(f"Error translating file {file}: {e}")
                error_count += 1
                if not ignore_error:
                    raise

    return error_count


def do_translate_file(settings: SettingsModel, ignore_error: bool = False) -> int:
    """
    Translate files synchronously, returning the number of errors encountered.

    Args:
        settings: Translation settings
        ignore_error: If True, continue translating other files when an error occurs

    Returns:
        Number of errors encountered during translation

    Raises:
        TranslationError: If a translation error occurs and ignore_error is False
        Exception: For other errors if ignore_error is False
    """
    try:
        return asyncio.run(do_translate_file_async(settings, ignore_error))
    except KeyboardInterrupt:
        logger.info("Translation interrupted by user (Ctrl+C)")
        return 1  # Return error count = 1 to indicate interruption
    except RuntimeError as e:
        # Handle the case where run() is called from a running event loop
        if "asyncio.run() cannot be called from a running event loop" in str(e):
            loop = asyncio.get_event_loop()
            try:
                return loop.run_until_complete(
                    do_translate_file_async(settings, ignore_error)
                )
            except KeyboardInterrupt:
                logger.info("Translation interrupted by user (Ctrl+C) in event loop")
                return 1  # Return error count = 1 to indicate interruption
        else:
            raise
