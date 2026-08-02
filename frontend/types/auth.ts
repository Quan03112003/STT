export interface LoginRequest{email:string;password:string}
export interface RegisterRequest{full_name:string;email:string;password:string}
export interface AuthUser{id:string;full_name:string;email:string;role:"ADMIN"|"USER"}
export interface AuthResponse{access_token:string;token_type:string;user:AuthUser}
