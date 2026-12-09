import type { AuthBroadcastEventType, AuthBroadcastMessage } from "@/types/auth";

export const AUTH_BROADCAST_CHANNEL_NAME = "clinic-auth";
const AUTH_LOCK_NAME = "clinic-auth-refresh";

function createSenderId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `tab-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export class AuthTabSync {
  private readonly senderId: string;
  private readonly channel: BroadcastChannel | null;

  public constructor(channelName = AUTH_BROADCAST_CHANNEL_NAME) {
    this.senderId = createSenderId();
    if (typeof BroadcastChannel !== "undefined") {
      this.channel = new BroadcastChannel(channelName);
    } else {
      this.channel = null;
    }
  }

  public publish(type: AuthBroadcastEventType): void {
    if (!this.channel) {
      return;
    }
    const payload: AuthBroadcastMessage = {
      type,
      senderId: this.senderId,
      timestamp: Date.now(),
    };
    this.channel.postMessage(payload);
  }

  public subscribe(handler: (event: AuthBroadcastMessage) => void): () => void {
    if (!this.channel) {
      return () => undefined;
    }
    const listener = (event: MessageEvent<unknown>) => {
      const data = event.data;
      if (
        typeof data !== "object" ||
        data === null ||
        !("type" in data) ||
        !("senderId" in data)
      ) {
        return;
      }
      const message = data as AuthBroadcastMessage;
      if (message.senderId === this.senderId) {
        return;
      }
      handler(message);
    };
    this.channel.addEventListener("message", listener);
    return () => {
      this.channel?.removeEventListener("message", listener);
    };
  }

  public close(): void {
    this.channel?.close();
  }
}

/**
 * Coordinates refresh calls across tabs using Web Locks API when supported.
 * Fallback for browsers without navigator.locks: executes directly inside the
 * tab's single-flight promise, relying on the backend's 10s refresh grace window
 * (REFRESH_GRACE_WINDOW_SECONDS) without persisting any state in storage.
 */
export async function withCrossTabRefreshLock<T>(work: () => Promise<T>): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks && typeof navigator.locks.request === "function") {
    return navigator.locks.request(AUTH_LOCK_NAME, async () => work());
  }
  return work();
}
