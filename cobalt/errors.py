"""Typed tool errors.

Design rule for Task 4: a tool NEVER raises into the agent loop. Every failure is
converted into a structured dict that is fed back to the model as the tool result,
so the model can explain the problem or retry with corrected arguments.

Each error carries:
  code       - stable machine string the eval harness asserts on
  message    - human-readable, shown to the user
  hint       - what the MODEL should do next (retry / ask the user / give up)
  details    - extra structured context (conflicts, valid options, ...)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ToolError(Exception):
    """Base class for every expected, recoverable tool failure."""

    code = "tool_error"
    retryable = False      # can the model fix this itself by re-calling?
    ask_user = False       # does the model need more info from the human?

    def __init__(self, message: str, hint: str = "", **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "error_code": self.code,
            "error": self.message,
        }
        if self.hint:
            out["hint"] = self.hint
        if self.retryable:
            out["retryable"] = True
        if self.ask_user:
            out["needs_user_input"] = True
        if self.details:
            out["details"] = self.details
        return out


# --------------------------------------------------------------------------
# Task 4, case 4: malformed arguments from the model
# --------------------------------------------------------------------------
class ValidationError(ToolError):
    code = "invalid_arguments"
    retryable = True


class MissingArgumentError(ValidationError):
    code = "missing_argument"
    retryable = True
    ask_user = True


class MalformedJSONError(ValidationError):
    """The model emitted tool-call arguments that are not valid JSON at all."""

    code = "malformed_tool_arguments"
    retryable = True


class UnknownToolError(ToolError):
    code = "unknown_tool"
    retryable = True


# --------------------------------------------------------------------------
# Task 4, case 2: unknown member
# --------------------------------------------------------------------------
class UnknownMemberError(ToolError):
    code = "unknown_member"
    ask_user = True


class InactiveMemberError(ToolError):
    code = "member_inactive"


# --------------------------------------------------------------------------
# Task 6: authorisation — acting for someone else
# --------------------------------------------------------------------------
class AuthorizationError(ToolError):
    code = "not_authorised"


# --------------------------------------------------------------------------
# Task 4, case 3: past date
# --------------------------------------------------------------------------
class PastDateError(ValidationError):
    code = "date_in_past"
    ask_user = True


class TooFarAheadError(ValidationError):
    code = "date_too_far_ahead"
    ask_user = True


class OutsideOpeningHoursError(ValidationError):
    code = "outside_opening_hours"
    ask_user = True


# --------------------------------------------------------------------------
# Task 4, case 1: double booking
# --------------------------------------------------------------------------
class SlotUnavailableError(ToolError):
    code = "slot_unavailable"
    ask_user = True


class UnknownResourceError(ValidationError):
    code = "unknown_resource"
    retryable = True
    ask_user = True


class UnknownBookingError(ToolError):
    code = "unknown_booking"
    ask_user = True


class BookingAlreadyCancelledError(ToolError):
    code = "booking_already_cancelled"


class BookingInPastError(ToolError):
    code = "booking_in_past"


class MailDeliveryError(ToolError):
    code = "mail_delivery_failed"


class NoInvoiceDataError(ToolError):
    code = "no_invoice_data"


@dataclass
class ErrorLogEntry:
    """Recorded for the Task 4 / Task 6 write-ups."""

    tool: str
    code: str
    message: str
    args: dict[str, Any] = field(default_factory=dict)
