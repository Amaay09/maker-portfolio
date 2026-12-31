export interface EmailContent{to:string[];cc:string[];subject:string;body:string;}
export type EmailAction="gmail.create_draft"|"gmail.send";
