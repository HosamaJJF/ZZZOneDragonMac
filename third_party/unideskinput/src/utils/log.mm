#include "utils/log.h"

#import <os/log.h>

static os_log_t g_logger;

static void EnsureLogger(void) {
  if (g_logger == nil) {
    g_logger = os_log_create("UnideskInput", "UnideskInput");
  }
}

void LogInfo(const char* message) {
  EnsureLogger();
  os_log(g_logger, "%{public}s", message);
}

void LogError(const char* message) {
  EnsureLogger();
  os_log_error(g_logger, "%{public}s", message);
}
