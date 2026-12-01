// Matches editing.curve_lut: shape-preserving cubic Hermite interpolation.
export const CURVE_GAP = .0001;
export function curvePoint(points, index, x, y) {
  const low=index===0?0:points[index-1][0]+CURVE_GAP;
  const high=index===points.length-1?1:points[index+1][0]-CURVE_GAP;
  return [Math.max(low,Math.min(high,x)),Math.max(0,Math.min(1,y))];
}
export function curveValue(points, q) {
  const n=points.length, h=[],d=[],m=Array(n).fill(0);
  for(let i=0;i<n-1;i++){h[i]=points[i+1][0]-points[i][0];d[i]=(points[i+1][1]-points[i][1])/h[i];}
  m[0]=d[0];m[n-1]=d[n-2];
  for(let i=1;i<n-1;i++)if(d[i-1]*d[i]>0){const a=2*h[i]+h[i-1],b=h[i]+2*h[i-1];m[i]=(a+b)/(a/d[i-1]+b/d[i]);}
  let i=0;while(i<n-2&&q>=points[i+1][0])i++;
  const t=Math.max(0,Math.min(1,(q-points[i][0])/h[i]));
  return Math.max(0,Math.min(1,(2*t**3-3*t*t+1)*points[i][1]+(t**3-2*t*t+t)*h[i]*m[i]+(-2*t**3+3*t*t)*points[i+1][1]+(t**3-t*t)*h[i]*m[i+1]));
}
