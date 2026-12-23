package com.pacheriya.nd_agent

import android.app.admin.DeviceAdminReceiver

// Device-admin receiver. Being a registered device admin is what lets the agent lock (lockNow) and wipe
// (wipeData) the phone remotely, and makes the app harder to uninstall. The user approves it once.
class NdAdminReceiver : DeviceAdminReceiver()
