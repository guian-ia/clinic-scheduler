export type UserRole =
  | "super_admin"
  | "clinic_admin"
  | "professional"
  | "receptionist";

export type AuthStatus =
  | "initializing"
  | "authenticated"
  | "unauthenticated"
  | "refreshing"
  | "error";

export interface LoginRequest {
  email: string;
  password: string;
}

export interface AccessTokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
}

export interface MeResponse {
  user_id: string;
  email: string;
  full_name: string;
  role: UserRole;
  clinic_id: string | null;
  clinic_status: string | null;
  professional_id: string | null;
  permissions: Record<string, boolean>;
}

export interface ValidationFieldError {
  field: string;
  message: string;
  error_type: string;
}

export interface ProblemDetail {
  type: string;
  title: string;
  status: number;
  detail: string;
  code: string;
  request_id: string | null;
  errors: ValidationFieldError[];
}

export type AuthBroadcastEventType =
  | "LOGOUT"
  | "SESSION_REFRESHED"
  | "SESSION_EXPIRED";

export interface AuthBroadcastMessage {
  type: AuthBroadcastEventType;
  senderId: string;
  timestamp: number;
}
