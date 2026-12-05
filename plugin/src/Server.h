#pragma once

#import <Foundation/Foundation.h>

namespace zzzbridge
{

void StartServer();

namespace transport
{
NSDictionary* ExecuteCommand(NSDictionary* request);
void HandleClient(int fd, NSString* token);
} // namespace transport

} // namespace zzzbridge
