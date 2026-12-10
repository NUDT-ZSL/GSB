export interface Elevator {
  id: string;
  floorCode: string;
  state: 'running' | 'stopped' | 'maintenance';
  lastFault: { code: string; upgradedAt: string } | null;
  maintained: boolean;
}

export interface FloorRecord {
  floorCode: string;
  floorIndex: number;
  elevators: Elevator[];
  maintained: boolean;
  lastFault: { code: string; upgradedAt: string } | null;
}

export interface TileFloor {
  floorCode: string;
  floorIndex: number;
  elevatorCount: number;
}

export interface TilePayload {
  tileIndex: number;
  buildingId: string;
  buildingName: string;
  floorFrom: number;
  floorTo: number;
  floors: TileFloor[];
}

export interface StatusPayload {
  buildingId: string;
  floorFrom: number;
  floorTo: number;
  floors: FloorRecord[];
}

export interface BuildingMeta {
  id: string;
  name: string;
  floorCount: number;
  elevatorTotal: number;
  noMaintenance: boolean;
  tiles: number;
  statusShards: number;
}

export interface TileIndexEntry {
  tileIndex: number;
  buildingId: string;
  floorFrom: number;
  floorTo: number;
}

export interface Manifest {
  scale: 'base' | 'scale3x';
  tileFloors: number;
  buildings: BuildingMeta[];
  tileIndex: TileIndexEntry[];
}

export type Lang = 'zh' | 'en';
export type Weight = 'regular' | 'bold';
