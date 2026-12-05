#pragma once

#include <memory>

#include "input/input_configuration.h"
#include "input/source/input_source.h"

namespace unideskinput {

// Delivers keyboard key state. Two interchangeable mechanisms exist: the
// GameController keyboard reports both the coalesced keyboard and every later
// connection, while an AppKit local monitor translates the NSEvent stream.
// Switching tears the active mechanism down before the other one is installed.
class KeyboardInputSource : public InputSource {
 public:
  explicit KeyboardInputSource(KeyboardSource source);
  ~KeyboardInputSource() override;
  void SetSource(KeyboardSource source);
  KeyboardSource GetSource() const;

 private:
  struct State;
  void Teardown();
  void SetupGameController();
  void SetupAppKit();

  std::unique_ptr<State> state_;
};

}  // namespace unideskinput
