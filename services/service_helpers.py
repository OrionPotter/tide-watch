def success_or_failure(success: bool, success_message: str, failure_message: str) -> tuple[bool, str]:
    return success, success_message if success else failure_message
