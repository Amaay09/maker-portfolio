export interface CalendarEvent { id:string; title:string; start:string; end:string; allDay:boolean; recurring:boolean; location?:string; description?:string; source:string; }
export interface CalendarConflict { first:CalendarEvent; second:CalendarEvent; overlapMinutes:number; }
