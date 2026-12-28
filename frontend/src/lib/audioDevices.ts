export type AudioOutputDevice = Pick<MediaDeviceInfo, "kind" | "deviceId">;

export function outputDeviceIds(devices: readonly AudioOutputDevice[]): Set<string> {
  return new Set(devices.filter((d) => d.kind === "audiooutput").map((d) => d.deviceId));
}

export function removedOutputDevices(previous: ReadonlySet<string>, current: ReadonlySet<string>): string[] {
  return [...previous].filter((id) => !current.has(id));
}
